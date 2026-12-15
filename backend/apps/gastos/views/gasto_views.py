from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db import transaction
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import ListView
from django.views.generic.edit import CreateView, UpdateView

from apps.core.envio_unico import EnvioDuplicado, EnvioUnicoMixin, reservar_envio, respuesta_envio_duplicado
from apps.core.parametros import fecha as leer_fecha, id_valido
from apps.core.scoping import almacenes_visibles
from apps.gastos.forms import GastoDistribucionFormSet, GastoForm
from apps.gastos.models import Gasto
from apps.gastos.services import (
    etiqueta_retiro,
    gastos_visibles,
    retiros_por_cotejar,
    validar_centros_del_concepto,
    validar_distribucion,
)
from apps.products.models import Almacen


class GastoListView(PermissionRequiredMixin, ListView):
    permission_required = "gastos.view_gasto"
    model = Gasto
    template_name = "gastos/gasto_list.html"
    context_object_name = "gastos"
    extra_context = {"active_module": "expenses"}
    paginate_by = 50

    def get_queryset(self):
        return gastos_visibles(self.request.user).select_related(
            "centro_costo", "concepto_gasto", "proveedor", "vehiculo"
        )


class _GastoDistribucionFormValidMixin(EnvioUnicoMixin):
    """Comparte entre alta y edición de Gasto la lógica de validar/guardar
    el formset de distribución (`es_compartido`), incluida la limpieza de
    las distribuciones ya guardadas si, al editar, se desmarca
    "compartido" -de lo contrario quedarían huérfanas, sin cuadrar contra
    `Gasto.distribucion_cuadra`-."""

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)
        # Guía contabilizadora de cada concepto, para mostrar al elegirlo
        # qué sí y qué no se registra en él (ver gasto-form.js).
        data["guia_conceptos"] = {
            str(c.pk): {
                "grupo": c.grupo.nombre,
                "cuenta": c.cuenta_contable,
                "descripcion": c.descripcion,
                "ejemplos": c.ejemplos,
                "criterio": c.criterio,
                "cuentaEnResultados": c.grupo.cuenta_en_resultados,
            }
            for c in data["form"].fields["concepto_gasto"].queryset.select_related("grupo")
        }
        if "formset" not in data:
            if self.request.method == "POST":
                data["formset"] = GastoDistribucionFormSet(self.request.POST, instance=self.object, prefix="distribuciones")
            else:
                data["formset"] = GastoDistribucionFormSet(instance=self.object, prefix="distribuciones")
        return data

    def form_valid(self, form):
        formset = GastoDistribucionFormSet(self.request.POST, instance=form.instance, prefix="distribuciones")
        es_compartido = form.cleaned_data.get("es_compartido")

        if es_compartido:
            if not formset.is_valid():
                return self.render_to_response(self.get_context_data(form=form, formset=formset))

            filas = [
                cd for f in formset
                if (cd := f.cleaned_data) and cd.get("centro_costo") and not cd.get("DELETE")
            ]
            errores = validar_distribucion(form.cleaned_data["importe"], [cd["monto"] for cd in filas])
            errores += validar_centros_del_concepto(
                form.cleaned_data.get("concepto_gasto"), [cd["centro_costo"] for cd in filas]
            )
            if errores:
                for error in errores:
                    form.add_error(None, error)
                return self.render_to_response(self.get_context_data(form=form, formset=formset))

        try:
            with transaction.atomic():
                envio = reservar_envio(self.request)
                self.object = form.save()
                if es_compartido:
                    formset.instance = self.object
                    formset.save()
                elif self.object.pk and self.object.distribuciones.exists():
                    self.object.distribuciones.all().delete()
                envio.completar(self.get_success_url())
        except EnvioDuplicado as duplicado:
            return respuesta_envio_duplicado(self.request, duplicado.url_resultado, self.success_url)

        messages.success(self.request, self.success_message)
        return HttpResponseRedirect(self.get_success_url())

    def form_invalid(self, form):
        messages.error(self.request, "No fue posible guardar el gasto. Revisa los campos.")
        return super().form_invalid(form)


class GastoCreateView(_GastoDistribucionFormValidMixin, PermissionRequiredMixin, CreateView):
    permission_required = "gastos.add_gasto"
    model = Gasto
    form_class = GastoForm
    template_name = "gastos/gasto_form.html"
    success_url = reverse_lazy("gastos:gasto-list")
    success_message = "Gasto registrado correctamente."
    extra_context = {"active_module": "expenses"}

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs


class GastoRetirosPorCotejarView(PermissionRequiredMixin, View):
    """Opciones del campo "Retiro de caja" del gasto: los retiros de tipo
    Gasto de la sucursal de salida en la fecha del gasto que aún no
    respaldan otro gasto (ver services.retiros_por_cotejar). Las pide
    gasto-form.js al cambiar la sucursal o la fecha."""

    def has_permission(self):
        usuario = self.request.user
        return usuario.has_perm("gastos.add_gasto") or usuario.has_perm("gastos.change_gasto")

    def get(self, request):
        sucursales = Almacen.objects.filter(tipo=Almacen.Tipo.SUCURSAL)
        visibles = almacenes_visibles(request.user)
        if visibles is not None:
            sucursales = sucursales.filter(pk__in=visibles)
        sucursal = sucursales.filter(pk=id_valido(request.GET.get("sucursal"))).first()
        retiros = retiros_por_cotejar(sucursal, leer_fecha(request.GET.get("fecha", "")[:10]))
        return JsonResponse({
            "retiros": [
                {"id": r.pk, "texto": etiqueta_retiro(r), "monto": str(r.monto), "descripcion": r.descripcion}
                for r in retiros
            ]
        })


class GastoUpdateView(_GastoDistribucionFormValidMixin, PermissionRequiredMixin, UpdateView):
    permission_required = "gastos.change_gasto"
    model = Gasto
    form_class = GastoForm
    template_name = "gastos/gasto_form.html"
    success_url = reverse_lazy("gastos:gasto-list")
    success_message = "Gasto actualizado correctamente."
    extra_context = {"active_module": "expenses"}

    def get_queryset(self):
        return gastos_visibles(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

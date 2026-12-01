from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db import transaction
from django.db.models import F, Q
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect
from django.urls import reverse
from django.views.generic import DetailView, ListView
from django.views.generic.edit import CreateView

from apps.core.envio_unico import EnvioDuplicado, EnvioUnicoMixin, reservar_envio, respuesta_envio_duplicado
from apps.core.errores import ERRORES_DE_NEGOCIO, mensajes_de_error
from apps.core.filtros_fecha import FiltroFechaMixin
from apps.core.parametros import id_valido
from apps.core.scoping import almacenes_visibles
from apps.cotizaciones.models import Cotizacion
from apps.fiscal.models import FormaPago
from apps.pedidos.models import Pedido
from apps.products.services import fijar_precios_autorizados, turno_abierto_de
from apps.ventas.models import Venta, VentaDetalle
from apps.ventas.forms import VentaForm, VentaDetalleFormSet, VentaPagoFormSet
from apps.cobros.services import generar_cuenta_por_cobrar
from apps.ventas.services import (
    procesar_lineas_venta,
    reporte_ventas_por_cobro,
    validar_efectivo_recibido,
    validar_pago_dividido,
    validar_stock_disponible,
    validar_venta_a_credito,
)


class VentaListView(FiltroFechaMixin, PermissionRequiredMixin, ListView):
    """Ventas del día (ver FiltroFechaMixin), filtrables además por forma
    de cobro con su total -ver ventas.services.reporte_ventas_por_cobro,
    que también arma el PDF de VentaReportePDFView con lo mismo-."""

    permission_required = "ventas.view_venta"
    model = Venta
    template_name = "ventas/venta_list.html"
    context_object_name = "ventas"
    extra_context = {"active_module": "sales"}
    filtro_fecha_campo = "fecha_venta"

    def get_forma_pago_filtro(self):
        pk = id_valido(self.request.GET.get("forma_pago"))
        return FormaPago.objects.filter(pk=pk).first() if pk else None

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .select_related(
                "cliente", "almacen", "factura", "factura_global", "forma_pago", "turno__punto_venta",
                "turno__usuario",
            )
            .prefetch_related("detalles", "pagos__forma_pago")
        )
        queryset = self.aplicar_filtro_fecha(queryset)
        visibles = almacenes_visibles(self.request.user)
        if visibles is not None:
            queryset = queryset.filter(almacen__in=visibles)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        forma_pago = self.get_forma_pago_filtro()
        context.update(reporte_ventas_por_cobro(context["object_list"], forma_pago))
        opciones = [r["forma_pago"] for r in context["resumen_cobro"]]
        if forma_pago is not None and forma_pago not in opciones:
            opciones.append(forma_pago)
        context["forma_pago_filtro"] = forma_pago
        context["formas_pago_opciones"] = opciones
        return context


class VentaReportePDFView(VentaListView):
    """Mismo listado (fecha + forma de cobro) que VentaListView, en PDF,
    con los turnos de caja de esas ventas: desde qué fecha y hora está
    abierto cada uno (y cuándo se cerró, si ya se cerró)."""

    def render_to_response(self, context, **response_kwargs):
        from apps.facturacion.models import Empresa
        from apps.ventas.pdf import generar_pdf_reporte_ventas

        turnos = {}
        for venta in context["ventas"]:
            if venta.turno_id is None:
                continue
            renglon = turnos.setdefault(venta.turno_id, {"turno": venta.turno, "ventas": 0, "monto": Decimal("0.00")})
            renglon["ventas"] += 1
            renglon["monto"] += venta.monto_cobro

        pdf = generar_pdf_reporte_ventas({
            "turnos": sorted(turnos.values(), key=lambda r: r["turno"].hora_apertura),
            "empresa": Empresa.objects.first(),
            "usuario": self.request.user,
            "fecha": context["fecha_filtro"],
            "forma_pago": context["forma_pago_filtro"],
            "ventas": context["ventas"],
            "total_cobro": context["total_cobro"],
            "resumen_cobro": context["resumen_cobro"],
        })
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="ventas-{context["fecha_filtro"]:%Y-%m-%d}.pdf"'
        return response


class VentaTicketView(PermissionRequiredMixin, DetailView):
    permission_required = "ventas.view_venta"
    model = Venta
    template_name = "ventas/venta_ticket.html"
    context_object_name = "venta"

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .select_related(
                "cliente",
                "almacen",
                "forma_pago",
                "turno",
                "turno__punto_venta",
                "turno__usuario",
                "cotizacion_origen",
                "cotizacion_origen__created_by",
                "pedido_origen",
                "pedido_origen__created_by",
            )
            .prefetch_related("detalles__producto__unidad_medida", "pagos__forma_pago")
        )
        visibles = almacenes_visibles(self.request.user)
        if visibles is not None:
            queryset = queryset.filter(almacen__in=visibles)
        return queryset

    def get(self, request, *args, **kwargs):
        # Cada carga de esta pantalla es un intento de impresión (automática
        # o vía el botón), así que aquí -no en get_context_data, que puede
        # llamarse más de una vez- es donde se cuenta: "Impresión: 1" la
        # primera vez, "Impresión: 2" en una reimpresión, etc.
        self.object = self.get_object()
        Venta.objects.filter(pk=self.object.pk).update(veces_impreso=F("veces_impreso") + 1)
        self.object.refresh_from_db(fields=["veces_impreso"])
        context = self.get_context_data(object=self.object)
        return self.render_to_response(context)

    def get_context_data(self, **kwargs):
        import base64

        from apps.facturacion.models import Empresa
        from apps.ventas.ticket import construir_ticket

        context = super().get_context_data(**kwargs)
        empresa = Empresa.objects.first()
        context["empresa"] = empresa

        almacen = self.object.almacen
        if almacen.impresora_nombre:
            # Solo se arma/embebe el payload ESC/POS si la sucursal ya tiene
            # una impresora configurada -si no, el ticket se comporta igual
            # que antes (solo el botón "Imprimir ticket" con window.print).
            context["ticket_data"] = {
                "printer": almacen.impresora_nombre,
                "data": base64.b64encode(construir_ticket(self.object, empresa)).decode("ascii"),
                "auto": almacen.imprimir_ticket_automatico,
            }
        return context


@permission_required("ventas.add_venta", raise_exception=True)
def recuperar_documento_view(request):
    """Punto de entrada único desde "Registrar venta" para recuperar una
    Cotización o un Pedido por folio y seguir su conversión en la
    pantalla especializada de cada uno -nunca intenta reimplementar esa
    conversión aquí, cada una ya tiene su propio comportamiento (líneas
    editables en Cotización, bloqueadas en Pedido porque ya aparta
    inventario)-. No se le pide al cajero elegir el tipo: primero prueba
    Cotización y, si no hay coincidencia, Pedido."""
    folio = request.GET.get("folio", "").strip()
    if not folio:
        messages.error(request, "Escribe un folio de cotización o pedido para recuperarlo.")
        return redirect("ventas:venta-create")

    visibles = almacenes_visibles(request.user)

    cotizaciones_qs = Cotizacion.objects.all()
    if visibles is not None:
        cotizaciones_qs = cotizaciones_qs.filter(almacen__in=visibles)
    cotizacion = cotizaciones_qs.filter(Q(numero_documento__iexact=folio) | Q(folio__iexact=folio)).first()
    if cotizacion is not None:
        return redirect("cotizaciones:cotizacion-convertir", pk=cotizacion.pk)

    pedidos_qs = Pedido.objects.all()
    if visibles is not None:
        pedidos_qs = pedidos_qs.filter(almacen__in=visibles)
    pedido = pedidos_qs.filter(Q(numero_documento__iexact=folio) | Q(folio__iexact=folio)).first()
    if pedido is not None:
        return redirect("pedidos:pedido-convertir", pk=pedido.pk)

    messages.error(request, f"No se encontró ninguna cotización ni pedido con el folio '{folio}'.")
    return redirect("ventas:venta-create")


# EnvioUnicoMixin: un doble clic o una recarga no registra la venta dos
# veces; lleva al ticket de la que ya se hizo (ver apps.core.envio_unico).
class VentaCreateView(PermissionRequiredMixin, EnvioUnicoMixin, CreateView):
    permission_required = "ventas.add_venta"
    model = Venta
    form_class = VentaForm
    template_name = "ventas/venta_form.html"
    success_message = "Venta registrada correctamente."
    extra_context = {"active_module": "sales"}

    def dispatch(self, request, *args, **kwargs):
        # La sucursal de la venta ya no la elige el cajero: se toma del
        # punto de venta de su turno propio y abierto (ver
        # products.services.turno_abierto_de) -si no tiene ninguno, no
        # tiene caso ni mostrarle el formulario, porque no hay de dónde
        # sacar la sucursal ni se podría cobrar al final.
        # Solo un turno de caja (Cobro): uno de mostrador no cobra.
        self.turno = turno_abierto_de(request.user, solo_cobro=True)
        if self.turno is None:
            messages.error(request, "No tienes un turno abierto en una caja. Ábrelo antes de registrar una venta.")
            return redirect("products:turno-list")
        self.almacen = self.turno.punto_venta.almacen
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        # Al terminar de registrar la venta, directo al ticket listo para
        # imprimir -no al listado-, para no obligar a un clic extra en el
        # mostrador.
        return reverse("ventas:venta-ticket", args=[self.object.pk])

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # almacen/turno ya no son campos del formulario (ver VentaForm):
        # se fijan aquí, directo en la instancia, antes de validar -así
        # form.save() los guarda igual que cualquier otro campo-.
        form.instance.almacen = self.almacen
        form.instance.turno = self.turno
        return form

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)
        if "formset" not in data:
            if self.request.method == "POST":
                data["formset"] = VentaDetalleFormSet(self.request.POST, instance=self.object, prefix="detalles")
            else:
                data["formset"] = VentaDetalleFormSet(instance=self.object, prefix="detalles")
        if "pagos_formset" not in data:
            if self.request.method == "POST":
                data["pagos_formset"] = VentaPagoFormSet(self.request.POST, instance=self.object, prefix="pagos")
            else:
                data["pagos_formset"] = VentaPagoFormSet(instance=self.object, prefix="pagos")
        data["turno"] = self.turno
        data["almacen"] = self.almacen
        return data

    def form_valid(self, form):
        formset = VentaDetalleFormSet(self.request.POST, instance=form.instance, prefix="detalles")
        pagos_formset = VentaPagoFormSet(self.request.POST, instance=form.instance, prefix="pagos")
        if not formset.is_valid():
            return self.render_to_response(self.get_context_data(form=form, formset=formset, pagos_formset=pagos_formset))

        almacen = self.almacen

        # El cobro se captura con una sola forma de pago, o dividido en
        # varias (ver Venta.pago_dividido) -nunca ambas-: si se dividió,
        # forma_pago se limpia aquí sin importar qué haya llegado en ese
        # campo del POST (el HTML lo oculta cuando el checkbox está
        # activo, pero eso tampoco es la garantía real).
        pago_dividido = form.cleaned_data.get("pago_dividido")
        if pago_dividido:
            form.instance.forma_pago = None
            # El "recibido" de un cobro dividido va en cada VentaPago; el de la
            # venta pudo quedar capturado (oculto) de cuando se eligió
            # Efectivo, y calcularía un cambio que no corresponde (B24).
            form.instance.efectivo_recibido = None
            if not pagos_formset.is_valid():
                return self.render_to_response(self.get_context_data(form=form, formset=formset, pagos_formset=pagos_formset))
        elif not form.cleaned_data.get("forma_pago"):
            form.add_error("forma_pago", 'Indica la forma de pago, o marca "Dividir el cobro".')
            return self.render_to_response(self.get_context_data(form=form, formset=formset, pagos_formset=pagos_formset))

        # El precio de una venta no lo captura el cajero -ni tampoco quien
        # levanta una cotización, misma regla-: se resuelve aquí con la
        # lista de precios del cliente -su "precio preferencial", o
        # "PUBLICO" si no tiene una propia- y la sucursal de la venta,
        # ignorando cualquier precio_unitario que haya llegado en el POST
        # -el campo es readonly en el HTML, pero eso no basta como
        # garantía-. Igual se fija la estrategia de salida siempre en FIFO
        # y el descuento en 0 (ver fijar_precios_autorizados).
        fijar_precios_autorizados(formset, form.cleaned_data.get("cliente"), almacen, VentaDetalle.Estrategia.FIFO)

        lineas = [
            (cd["producto"], cd["cantidad"], VentaDetalle.Estrategia.FIFO)
            for f in formset
            if (cd := f.cleaned_data) and cd.get("producto") and not cd.get("DELETE")
        ]
        if not lineas:
            form.add_error(None, "Agrega al menos un producto a la venta.")
            return self.render_to_response(self.get_context_data(form=form, formset=formset, pagos_formset=pagos_formset))

        errores_stock = validar_stock_disponible(almacen, lineas)
        if errores_stock:
            for error in errores_stock:
                form.add_error(None, error)
            return self.render_to_response(self.get_context_data(form=form, formset=formset, pagos_formset=pagos_formset))

        try:
            with transaction.atomic():
                envio = reservar_envio(self.request)
                self.object = form.save()
                formset.instance = self.object
                formset.save()

                if pago_dividido:
                    # El total real (self.object.total) solo se conoce
                    # hasta aquí, con los detalles ya guardados y su
                    # precio resuelto -por eso el cobro dividido se valida
                    # después de formset.save(), no antes-.
                    montos = [
                        cd["monto"]
                        for f in pagos_formset
                        if (cd := f.cleaned_data) and cd.get("forma_pago") and not cd.get("DELETE")
                    ]
                    errores_pago = validar_pago_dividido(self.object.total, montos)
                    if errores_pago:
                        raise ValueError(" ".join(errores_pago))
                    pagos_formset.instance = self.object
                    pagos_formset.save()
                else:
                    # Igual que arriba: self.object.total (la suma de los
                    # detalles ya guardados) solo se conoce hasta aquí, así
                    # que esta comparación no puede vivir en Venta.clean().
                    validar_efectivo_recibido(self.object)

                # La venta ya tiene su total real: aquí, no antes, es donde
                # se puede validar el crédito con el monto exacto.
                error_credito = validar_venta_a_credito(
                    self.object.cliente, self.object.forma_pago, self.object.total
                )
                if error_credito:
                    raise ValueError(error_credito)
                procesar_lineas_venta(self.object)
                if self.object.forma_pago and self.object.forma_pago.clave == Venta.CLAVE_CREDITO:
                    generar_cuenta_por_cobrar(self.object)
                envio.completar(self.get_success_url())
        except EnvioDuplicado as duplicado:
            return respuesta_envio_duplicado(self.request, duplicado.url_resultado, "ventas:venta-list")
        except ERRORES_DE_NEGOCIO as e:
            for mensaje in mensajes_de_error(e):
                form.add_error(None, mensaje)
            return self.render_to_response(self.get_context_data(form=form, formset=formset, pagos_formset=pagos_formset))

        messages.success(self.request, self.success_message)
        return HttpResponseRedirect(self.get_success_url())

    def form_invalid(self, form):
        messages.error(self.request, "No fue posible registrar la venta. Revisa los campos.")
        return super().form_invalid(form)

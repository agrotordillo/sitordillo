import json

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory
from django.urls import reverse
from django.utils import timezone

from apps.core.archivos import ComprobanteFormMixin
from apps.core.forms import BaseModelForm
from apps.core.parametros import fecha as leer_fecha, id_valido
from apps.core.scoping import almacenes_visibles
from apps.products.models import Almacen
from apps.proveedores.models import Proveedor
from apps.ventas.models import RetiroEfectivo
from .models import CentroCosto, ConceptoGasto, Gasto, GastoDistribucion, GrupoGasto, Vehiculo
from .services import datos_retiro, etiqueta_retiro, retiros_por_cotejar


def conceptos_agrupados(queryset):
    """Opciones del select de concepto de gasto agrupadas por su grupo
    (<optgroup>), para no tener que buscar entre más de cien conceptos en
    una sola lista."""
    opciones = [("", "---------")]
    grupo_actual, bloque = None, []
    for concepto in queryset.select_related("grupo").order_by("grupo__orden", "grupo__nombre", "nombre"):
        if concepto.grupo != grupo_actual:
            if bloque:
                opciones.append((grupo_actual.nombre, bloque))
            grupo_actual, bloque = concepto.grupo, []
        bloque.append((concepto.pk, concepto.nombre))
    if bloque:
        opciones.append((grupo_actual.nombre, bloque))
    return opciones


class CentroCostoForm(BaseModelForm):
    class Meta:
        model = CentroCosto
        fields = ["codigo", "nombre", "tipo", "almacen", "descripcion"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["almacen"].queryset = Almacen.objects.filter(is_active=True, tipo=Almacen.Tipo.SUCURSAL)
        self.fields["almacen"].required = False
        self.fields["codigo"].required = False
        self.fields["descripcion"].required = False


class ConceptoGastoForm(BaseModelForm):
    class Meta:
        model = ConceptoGasto
        fields = ["grupo", "nombre", "cuenta_contable", "naturaleza", "descripcion", "ejemplos", "criterio"]
        widgets = {
            "descripcion": forms.Textarea(attrs={"rows": 2}),
            "ejemplos": forms.Textarea(attrs={"rows": 2}),
            "criterio": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["grupo"].queryset = GrupoGasto.objects.filter(is_active=True)
        for campo in ("cuenta_contable", "descripcion", "ejemplos", "criterio"):
            self.fields[campo].required = False


class VehiculoForm(BaseModelForm):
    class Meta:
        model = Vehiculo
        fields = ["nombre", "tipo", "placas", "centro_costo", "responsable", "descripcion"]
        widgets = {
            "descripcion": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["centro_costo"].queryset = CentroCosto.objects.filter(is_active=True)
        for campo in ("placas", "centro_costo", "responsable", "descripcion"):
            self.fields[campo].required = False


class RetiroDeCajaField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return etiqueta_retiro(obj)


class GastoForm(ComprobanteFormMixin, BaseModelForm):
    # No se guarda: la sucursal de salida sale del retiro (de su turno).
    # Sirve, junto con la fecha, para acotar qué retiros se ofrecen (ver
    # services.retiros_por_cotejar y gasto-form.js).
    sucursal = forms.ModelChoiceField(
        queryset=Almacen.objects.none(), required=False, label="Sucursal de salida",
    )

    class Meta:
        model = Gasto
        # El turno no se captura: lo pone Gasto.clean() a partir del retiro.
        fields = [
            "centro_costo", "concepto_gasto", "vehiculo", "proveedor", "retiro", "descripcion", "referencia",
            "condicion", "responsable", "fecha", "importe", "facturado", "referencia_factura", "comprobante",
            "es_compartido", "observaciones",
        ]
        field_classes = {"retiro": RetiroDeCajaField}
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "observaciones": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Al editar, cada select conserva el valor que el gasto ya tenía
        # aunque hoy no sea elegible (concepto, unidad o centro
        # desactivado). `Q(pk=None)` no coincide con nada, así que en un
        # alta solo quedan las opciones vigentes.
        actual = self.instance
        turno_actual = actual.retiro.turno if actual.retiro_id else None
        centros_costo = CentroCosto.objects.filter(Q(is_active=True) | Q(pk=actual.centro_costo_id))
        sucursales = Almacen.objects.filter(tipo=Almacen.Tipo.SUCURSAL).filter(
            Q(is_active=True) | Q(pk=turno_actual.punto_venta.almacen_id if turno_actual else None)
        )
        # El origen del gasto (quién lo paga) sí queda acotado a la
        # sucursal del usuario restringido; a diferencia del destino de
        # una distribución (GastoDistribucionForm), que necesita poder
        # abarcar sucursales que no son la suya.
        visibles = almacenes_visibles(user) if user is not None else None
        if visibles is not None:
            centros_costo = centros_costo.filter(almacen__in=visibles)
            sucursales = sucursales.filter(pk__in=visibles)
        self.fields["centro_costo"].queryset = centros_costo
        self.fields["sucursal"].queryset = sucursales

        if not self.is_bound:
            if not actual.pk:
                self.initial.setdefault("fecha", timezone.localdate())
            if turno_actual:
                self.initial.setdefault("sucursal", turno_actual.punto_venta.almacen_id)
            elif len(sucursales[:2]) == 1:
                self.initial.setdefault("sucursal", sucursales[0].pk)

        # Retiro de caja: los de tipo Gasto que registraron las cajeras de
        # la sucursal de salida en la fecha del gasto y que aún no respaldan
        # otro gasto -Administración lo registra después, no siempre el
        # mismo día-. Al editar se conserva el retiro que ya tenía.
        sucursal = sucursales.filter(pk=id_valido(self._valor("sucursal"))).first()
        retiros = retiros_por_cotejar(sucursal, leer_fecha(str(self._valor("fecha") or "")[:10]))
        self.fields["retiro"].queryset = RetiroEfectivo.objects.filter(
            Q(pk__in=retiros.values("pk")) | Q(pk=actual.retiro_id)
        ).select_related("turno__punto_venta", "turno__usuario", "turno__factura_global").order_by("fecha")
        self.fields["retiro"].error_messages["invalid_choice"] = (
            "Elige un retiro de la sucursal de salida, de la fecha del gasto y que no esté ligado a otro gasto."
        )
        self.fields["retiro"].widget.attrs.update({
            "data-retiros-url": reverse("gastos:retiros-por-cotejar"),
            "data-retiros": json.dumps({str(r.pk): datos_retiro(r) for r in self.fields["retiro"].queryset}),
        })
        conceptos = ConceptoGasto.objects.filter(Q(is_active=True) | Q(pk=actual.concepto_gasto_id))
        self.fields["concepto_gasto"].queryset = conceptos
        self.fields["concepto_gasto"].choices = conceptos_agrupados(conceptos)
        self.fields["vehiculo"].queryset = Vehiculo.objects.filter(Q(is_active=True) | Q(pk=actual.vehiculo_id))
        self.fields["vehiculo"].required = False
        self.fields["proveedor"].queryset = Proveedor.objects.filter(is_active=True)
        self.fields["proveedor"].required = False
        # El retiro es obligatorio en todo gasto (ver Gasto.clean()), pero
        # se deja opcional aquí para que el error sea el del modelo, que
        # explica qué se espera, y no el genérico de Django.
        self.fields["retiro"].required = False
        self.fields["referencia"].required = False
        self.fields["responsable"].required = False
        self.fields["referencia_factura"].required = False
        self.fields["comprobante"].required = False
        self.fields["observaciones"].required = False

    def _valor(self, campo):
        """Lo capturado en `campo` (al recibir el formulario) o su valor
        inicial (al mostrarlo)."""
        if self.is_bound:
            return self.data.get(self.add_prefix(campo))
        valor = self.initial.get(campo)
        return valor.isoformat() if hasattr(valor, "isoformat") else valor

    def clean(self):
        cleaned = super().clean()
        sucursal, retiro = cleaned.get("sucursal"), cleaned.get("retiro")
        if sucursal and retiro and retiro.turno.punto_venta.almacen_id != sucursal.pk:
            self.add_error("retiro", "El retiro elegido no es de la sucursal de salida.")
        return cleaned


class GastoDistribucionForm(BaseModelForm):
    class Meta:
        model = GastoDistribucion
        fields = ["centro_costo", "monto"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Cualquier tipo de centro de costo puede recibir parte de un gasto
        # compartido (p. ej. una factura de gasolina repartida entre
        # Transportes, Administración y Gasto personal).
        self.fields["centro_costo"].queryset = CentroCosto.objects.filter(is_active=True)
        self.fields["monto"].widget.attrs.update({
            "class": (self.fields["monto"].widget.attrs.get("class", "") + " fs-monto").strip(),
            "step": "0.01",
            "min": "0.01",
        })


GastoDistribucionFormSet = inlineformset_factory(
    Gasto,
    GastoDistribucion,
    form=GastoDistribucionForm,
    extra=1,
    can_delete=True,
)

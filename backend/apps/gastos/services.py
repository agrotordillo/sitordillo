from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.utils import timezone

from apps.core.scoping import almacenes_visibles
from apps.gastos.models import CentroCosto, Gasto, GastoDistribucion, GrupoGasto, mensaje_solo_personal
from apps.ventas.models import RetiroEfectivo, VentaDetalle


def retiros_por_cotejar(almacen, fecha):
    """Retiros de tipo Gasto que registraron las cajeras de `almacen` en
    `fecha` y que aún no respaldan ningún gasto: Administración registra el
    gasto después -no siempre el mismo día- cotejando la salida de caja, y
    un retiro cubre un solo gasto (ver Gasto.clean())."""
    if almacen is None or fecha is None:
        return RetiroEfectivo.objects.none()
    return (
        RetiroEfectivo.objects.filter(
            turno__punto_venta__almacen=almacen, tipo=RetiroEfectivo.Tipo.GASTO, fecha__date=fecha,
            gasto__isnull=True,
        )
        .select_related("turno__punto_venta", "turno__usuario", "turno__factura_global")
        .order_by("fecha")
    )


def _factura_global_de(turno):
    try:
        return turno.factura_global
    except ObjectDoesNotExist:
        return None


def datos_retiro(retiro):
    """Lo que se muestra de un retiro al cotejarlo en un gasto, igual que el
    Excel de pólizas: monto, lo que anotó la cajera, el turno con su fecha
    corta y la factura global (Público en general) de ese turno -"la
    factura donde sale el gasto"-, con su folio fiscal (UUID)."""
    turno = retiro.turno
    factura = _factura_global_de(turno)
    estatus_factura = ""
    if factura is not None and factura.estatus != factura.Estatus.TIMBRADA:
        estatus_factura = factura.get_estatus_display().lower()
    return {
        "id": retiro.pk,
        "monto": str(retiro.monto),
        "descripcion": retiro.descripcion,
        "hora": f"{timezone.localtime(retiro.fecha):%H:%M}",
        "turno": turno.folio,
        "fecha_turno": f"{turno.fecha:%d/%m/%y}",
        "caja": turno.punto_venta.nombre,
        "cajero": turno.usuario.get_full_name() or turno.usuario.get_username(),
        "factura": factura.serie_folio if factura is not None else "",
        "estatus_factura": estatus_factura,
        "uuid": factura.uuid_fiscal if factura is not None else "",
    }


def etiqueta_retiro(retiro):
    """Cómo se muestra un retiro al elegirlo en un gasto: folio, monto, lo
    que anotó la cajera, turno con su fecha corta, factura global del turno
    y quién lo retiró."""
    d = datos_retiro(retiro)
    if d["factura"]:
        factura = f"Fact. global {d['factura']}" + (f" ({d['estatus_factura']})" if d["estatus_factura"] else "")
    else:
        factura = "sin factura global"
    return (
        f"{retiro.folio} · ${retiro.monto:,.2f} · {retiro.descripcion[:50]} · "
        f"Turno {d['turno']} del {d['fecha_turno']} · {factura} · {d['cajero']} {d['hora']}"
    )


def gastos_visibles(user):
    """Gastos que `user` puede ver, abrir o descargar (su comprobante). Un
    usuario restringido a sucursal solo ve los de sus sucursales; de paso
    excluye los centros de costo sin almacén (proyectos, unidades de
    negocio, administración, personal): ese gasto corporativo/personal no
    es suyo. Es el mismo filtro para el listado, la edición y la descarga
    de comprobantes -no basta con ocultarlo del listado (B09 en
    docs/AUDITORIA.md)-."""
    queryset = Gasto.objects.all()
    visibles = almacenes_visibles(user)
    if visibles is not None:
        queryset = queryset.filter(centro_costo__almacen__in=visibles)
    return queryset


def validar_distribucion(importe_total, montos):
    """Valida que el reparto manual de un gasto compartido cuadre EXACTO
    contra el importe total. No promedia ni ajusta nada por su cuenta: si no
    cuadra, regresa el error para que el usuario corrija las cantidades a
    mano (p. ej. porque una sucursal con más personal consume más agua que
    otra y no le toca una parte igual)."""
    errores = []
    montos = [m for m in montos if m is not None]
    if not montos:
        errores.append("Agrega al menos un centro de costo para distribuir el gasto.")
        return errores

    suma = sum(montos, Decimal("0.00"))
    if suma != importe_total:
        diferencia = importe_total - suma
        if diferencia > 0:
            detalle = f"faltan ${diferencia} por asignar"
        else:
            detalle = f"sobran ${-diferencia} asignados de más"
        errores.append(
            f"La suma de las cantidades por centro de costo (${suma}) debe ser exactamente igual al importe del "
            f"gasto (${importe_total}): {detalle}."
        )
    return errores


def validar_centros_del_concepto(concepto_gasto, centros_costo):
    """Valida que los centros entre los que se reparte un gasto compartido
    admitan su concepto: un gasto personal de los dueños no puede quedar
    repartido a una sucursal (ver ConceptoGasto.admite_centro). La
    validación del centro de origen de un gasto no compartido la hace
    Gasto.clean()."""
    if concepto_gasto is None:
        return []
    if any(not concepto_gasto.admite_centro(centro) for centro in centros_costo):
        return [mensaje_solo_personal(concepto_gasto)]
    return []


def gasto_directo_por_centro(centro_costo, fecha_inicio, fecha_fin):
    """Suma de gastos no compartidos registrados directamente contra este
    centro de costo en el periodo. Excluye los gastos Cancelados -su
    condición de seguimiento, no is_active-, ya que un gasto cancelado no
    representa una salida real de dinero, y los de conceptos que no son
    gasto de operación (compra de activo fijo, retiros de la propietaria,
    transferencias a proyectos): se registran para no perder su rastro,
    pero no son gasto del periodo."""
    total = Gasto.objects.filter(
        centro_costo=centro_costo,
        es_compartido=False,
        fecha__gte=fecha_inicio,
        fecha__lte=fecha_fin,
        concepto_gasto__grupo__clasificacion=GrupoGasto.Clasificacion.GASTO,
    ).exclude(condicion=Gasto.Condicion.CANCELADO).aggregate(total=Sum("importe"))["total"]
    return total or Decimal("0.00")


def gasto_distribuido_por_centro(centro_costo, fecha_inicio, fecha_fin):
    """Suma de lo que le corresponde a este centro de costo de gastos
    compartidos con otros centros de costo, según el reparto manual capturado.
    Excluye los gastos Cancelados y los que no son gasto de operación,
    igual que gasto_directo_por_centro()."""
    total = GastoDistribucion.objects.filter(
        centro_costo=centro_costo,
        gasto__es_compartido=True,
        gasto__fecha__gte=fecha_inicio,
        gasto__fecha__lte=fecha_fin,
        gasto__concepto_gasto__grupo__clasificacion=GrupoGasto.Clasificacion.GASTO,
    ).exclude(gasto__condicion=Gasto.Condicion.CANCELADO).aggregate(total=Sum("monto"))["total"]
    return total or Decimal("0.00")


def ventas_por_almacen(almacen, fecha_inicio, fecha_fin):
    """Total vendido (neto de descuento) en el almacén/sucursal durante el
    periodo, agregado a nivel de línea de venta para no tener que recorrer
    cada `Venta` en Python."""
    neto = ExpressionWrapper(
        F("cantidad") * F("precio_unitario") * (Decimal("1") - F("descuento") / Decimal("100")),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )
    total = (
        VentaDetalle.objects.filter(
            venta__almacen=almacen,
            venta__fecha_venta__date__gte=fecha_inicio,
            venta__fecha_venta__date__lte=fecha_fin,
        )
        .annotate(neto=neto)
        .aggregate(total=Sum("neto"))["total"]
    )
    return total or Decimal("0.00")


def resumen_comparativo(fecha_inicio, fecha_fin, centros_costo_qs=None):
    """Comparativo de ventas vs. gasto total (directo + distribuido) por
    cada centro de costo de tipo Sucursal en el periodo dado. No promedia
    entre sucursales: cada una se calcula con su propio gasto real.

    `centros_costo_qs` permite acotar a un subconjunto (p. ej. las
    sucursales visibles para un usuario restringido); por default
    considera todas."""
    resumen = []
    centros = (centros_costo_qs if centros_costo_qs is not None else CentroCosto.objects.all()).filter(
        is_active=True, tipo=CentroCosto.Tipo.SUCURSAL
    ).select_related("almacen").order_by("nombre")
    for centro in centros:
        ventas = ventas_por_almacen(centro.almacen, fecha_inicio, fecha_fin) if centro.almacen_id else Decimal("0.00")
        gasto_directo = gasto_directo_por_centro(centro, fecha_inicio, fecha_fin)
        gasto_distribuido = gasto_distribuido_por_centro(centro, fecha_inicio, fecha_fin)
        gasto_total = gasto_directo + gasto_distribuido
        resumen.append({
            "centro_costo": centro,
            "ventas": ventas,
            "gasto_directo": gasto_directo,
            "gasto_distribuido": gasto_distribuido,
            "gasto_total": gasto_total,
            "resultado": ventas - gasto_total,
        })
    return resumen

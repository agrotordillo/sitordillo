from decimal import Decimal

from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum

from apps.core.scoping import almacenes_visibles
from apps.gastos.models import CentroCosto, Gasto, GastoDistribucion, GrupoGasto, mensaje_solo_personal
from apps.products.models import PuntoVenta, Turno
from apps.ventas.models import VentaDetalle


def turnos_de_caja_del_dia(almacen, fecha):
    """Turnos de caja de `almacen` que operaron en `fecha`, abiertos o ya
    cerrados: los gastos no siempre se registran el mismo día en que salió
    el dinero, así que se elige la sucursal y la fecha y se ofrece el turno
    de entonces. Un turno operó ese día si se abrió ese día o antes y no se
    había cerrado antes de ese día. Solo turnos de caja (Cobro): uno de
    mostrador no maneja dinero."""
    if almacen is None or fecha is None:
        return Turno.objects.none()
    return (
        Turno.objects.filter(
            punto_venta__almacen=almacen, punto_venta__tipo=PuntoVenta.Tipo.COBRO, fecha__lte=fecha,
        )
        .filter(Q(hora_cierre__isnull=True) | Q(hora_cierre__date__gte=fecha))
        .select_related("punto_venta", "usuario")
        .order_by("hora_apertura")
    )


def etiqueta_turno(turno):
    """Cómo se muestra un turno al elegirlo en un gasto: folio, caja, día,
    cajero y si sigue abierto."""
    cajero = turno.usuario.get_full_name() or turno.usuario.get_username()
    estado = "abierto" if turno.esta_abierto else "cerrado"
    return f"{turno.folio} · {turno.punto_venta.nombre} · {turno.fecha:%d/%m/%Y} · {cajero} ({estado})"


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

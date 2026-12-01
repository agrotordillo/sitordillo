"""Borra las transacciones de prueba (ventas, compras, inventario, traspasos,
cotizaciones, pedidos, cuentas por cobrar/pagar y facturas) antes de importar
el historial real de scv_web (ver import_legacy_ventas / import_legacy_compras).

Decisión del usuario (2026-10-26): hasta la importación, en sitordillo solo
son datos reales los catálogos -productos, clientes, proveedores- y los
gastos; todo lo transaccional es de prueba y se borra. No se tocan catálogos,
turnos (los gastos reales los referencian), retiros de caja, gastos ni la
configuración (bancos, empresa, recetas de conversión).

Sin --aplicar solo muestra cuánto se borraría. Se niega a correr si ya hay
ventas o compras importadas del sistema anterior: a partir de ahí lo
transaccional ya no es de prueba. Salvo con --conservar-historial (QA,
2026-12-01): borra solo lo hecho en sitordillo -las pruebas- y deja intacto
lo importado de scv_web (ventas, devoluciones, compras, cuentas por pagar y
el inventario inicial), para poder cargar el inventario de una copia más
reciente con import_legacy_existencias --reemplazar.
"""
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

HECHO_AQUI = Q(id_legado__isnull=True)
# Del que depende de otros al que no: cada modelo se borra en este orden, para
# que ninguna referencia PROTECT lo impida. Con --conservar-historial solo se
# borra la parte de cada modelo que cumple su filtro (lo hecho en sitordillo);
# sin filtro, el modelo no tiene nada importado de scv_web.
ORDEN_DE_BORRADO = [
    ("facturacion.Factura", None),
    ("cobros.Cobro", None),
    ("cobros.CuentaPorCobrar", None),
    ("pagos.Pago", HECHO_AQUI),
    ("pagos.ReciboPago", HECHO_AQUI),
    ("pagos.CuentaPorPagar", HECHO_AQUI),
    ("ventas.DevolucionClienteDetalle", Q(devolucion__id_legado__isnull=True)),
    ("ventas.DevolucionCliente", HECHO_AQUI),
    ("cotizaciones.CotizacionDetalle", None),
    ("cotizaciones.Cotizacion", None),
    ("pedidos.PedidoDetalleLote", None),
    ("pedidos.PedidoDetalle", None),
    ("pedidos.Pedido", None),
    ("ventas.VentaDetalleLote", None),
    ("ventas.VentaPago", Q(venta__id_legado__isnull=True)),
    ("ventas.VentaDetalle", Q(venta__id_legado__isnull=True)),
    ("ventas.Venta", HECHO_AQUI),
    ("facturacion.FacturaGlobal", Q(ventas__isnull=True)),
    ("traspasos.TraspasoLote", None),
    ("traspasos.TraspasoDetalle", None),
    ("traspasos.Traspaso", None),
    ("inventario.MovimientoAlmacenLote", None),
    ("inventario.MovimientoAlmacenDetalle", None),
    ("inventario.MovimientoAlmacen", None),
    ("inventario.Conversion", None),
    ("inventario.EnsamblePaquete", None),
    # El inventario inicial (import_legacy_existencias) son los lotes
    # "INICIAL" y sus movimientos MOVI-.
    ("inventario.MovimientoInventario", ~Q(folio__startswith="MOVI-")),
    ("inventario.Lote", ~Q(numero_lote="INICIAL")),
    ("compras.OrdenCompraDetalle", Q(orden_compra__id_legado__isnull=True)),
    ("compras.OrdenCompra", HECHO_AQUI),
]


class Command(BaseCommand):
    help = "Borra las transacciones de prueba antes de importar el historial de scv_web."

    def add_arguments(self, parser):
        parser.add_argument("--aplicar", action="store_true", help="Borra de verdad (sin esto solo cuenta).")
        parser.add_argument(
            "--conservar-historial", action="store_true",
            help="Con historial de scv_web ya importado: borra solo lo hecho en sitordillo y conserva lo importado.",
        )

    def handle(self, *args, **options):
        conservar = options["conservar_historial"]
        Venta = apps.get_model("ventas", "Venta")
        OrdenCompra = apps.get_model("compras", "OrdenCompra")
        if not conservar and (
            Venta.objects.exclude(id_legado=None).exists() or OrdenCompra.objects.exclude(id_legado=None).exists()
        ):
            raise CommandError(
                "Ya hay ventas o compras importadas del sistema anterior: lo transaccional ya no es de prueba "
                "y este comando no se puede usar. Para borrar solo lo hecho en sitordillo y conservar lo "
                "importado, usa --conservar-historial."
            )

        def a_borrar(etiqueta, filtro):
            qs = apps.get_model(etiqueta).objects.all()
            return qs.filter(filtro) if conservar and filtro is not None else qs

        for etiqueta, filtro in ORDEN_DE_BORRADO:
            self.stdout.write(f"  {etiqueta}: {a_borrar(etiqueta, filtro).count():,}")
        if not options["aplicar"]:
            self.stdout.write(self.style.WARNING("Sin --aplicar: no se borró nada."))
            return

        with transaction.atomic():
            MovimientoAlmacen = apps.get_model("inventario", "MovimientoAlmacen")
            # Un movimiento puede apuntar a otro (PROTECT): primero los que apuntan.
            MovimientoAlmacen.objects.exclude(movimiento_relacionado=None).delete()
            for etiqueta, filtro in ORDEN_DE_BORRADO:
                a_borrar(etiqueta, filtro).delete()
        self.stdout.write(self.style.SUCCESS("Transacciones de prueba borradas."))
        if conservar:
            self.stdout.write(
                "Las pruebas pudieron mover el inventario inicial: cárgalo de nuevo con "
                "import_legacy_existencias --corte AAAA-MM-DD --reemplazar."
            )

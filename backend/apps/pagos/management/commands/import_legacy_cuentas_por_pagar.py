"""Importa las cuentas por pagar de las compras históricas de scv_web (el
sistema anterior) desde datos/scv_web/cuentas_por_pagar.tsv y
pagos_proveedor.tsv, que genera exportar_scv_web.

En scv_web cada compra a crédito genera un adeudo (monto, vencimiento,
pagado y saldo) y los pagos a proveedores se aplican a esos adeudos.
Decisiones del usuario (2026-12-01):
  - Cada compra a crédito ya importada (OrdenCompra.id_legado, ver
    import_legacy_compras) lleva su CuentaPorPagar con el monto y el
    vencimiento de su adeudo, y su historial de pagos: cada pago de scv_web
    es un ReciboPago, con un Pago por cada compra que liquidó. Así el saldo
    por proveedor cuadra con scv_web.
  - Los adeudos sin compra en sitordillo (compras anteriores a la
    exportación u otros gastos) quedan fuera por ahora.
  - Un pago INACTIVO en scv_web (pendiente de su nota de crédito) entra
    inactivo (Pago.is_active): no cuenta en el saldo, igual que allá.
  - Forma de pago: la de mayor importe de cada pago (un Pago de sitordillo
    lleva una sola); NOTA DE CRÉDITO es compensación (17). scv_web no guarda
    el banco del pago: van sin banco.
  - Es repetible: agrega las cuentas y los pagos nuevos, actualiza los que
    se activaron o desactivaron, quita los que se cancelaron después en
    scv_web y recalcula el estatus de cada cuenta. --dry-run hace todo y lo
    deshace, para que lo que reporta sea exacto.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max, Sum

from apps.compras.models import OrdenCompra
from apps.core import scv_web
from apps.core.scv_web import decimal, texto
from apps.pagos.models import CuentaPorPagar, Pago, ReciboPago

COLUMNAS_CUENTA = ["id_compra", "id", "fecha", "vencimiento", "importe", "estado"]
COLUMNAS_PAGO = ["id", "id_pago", "id_compra", "fecha", "estado", "importe", "clave_sat", "metodo", "referencia"]
LOTE = 2000
CERO = Decimal("0.00")


class Command(BaseCommand):
    help = "Importa las cuentas por pagar y los pagos de las compras históricas de scv_web."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Hace todo y lo deshace: solo reporta.")
        parser.add_argument("--directorio", default=str(scv_web.DATA_DIR))

    def handle(self, *args, **options):
        directorio = options["directorio"]
        try:
            adeudos = list(scv_web.leer_tsv(directorio, "cuentas_por_pagar", COLUMNAS_CUENTA))
            aplicaciones = list(scv_web.leer_tsv(directorio, "pagos_proveedor", COLUMNAS_PAGO))
        except (ValueError, FileNotFoundError) as exc:
            raise CommandError(str(exc)) from exc
        self.formas = scv_web.formas_pago_por_clave()
        for clave in ("99", Pago.CLAVE_COMPENSACION):
            if self.formas.get(clave) is None:
                raise CommandError(f"Falta la forma de pago SAT {clave} en el catálogo fiscal.")
        legadas = OrdenCompra.objects.exclude(id_legado=None)
        self.compras = dict(legadas.values_list("id_legado", "pk"))
        self.proveedores = dict(legadas.values_list("id_legado", "proveedor_id"))
        self.stats = {
            "cuentas": 0, "cuentas_ya": 0, "sin_compra": 0, "adeudo_no_activo": 0, "pagos": 0, "recibos": 0,
            "pagos_ya": 0, "activados": 0, "desactivados": 0, "quitados": 0, "pagos_sin_cuenta": 0,
        }

        with transaction.atomic():
            cuentas = self._cuentas(adeudos)
            self._pagos(aplicaciones, cuentas, {int(f["id_compra"]) for f in adeudos})
            estatus, saldo = self._estatus()
            if options["dry_run"]:
                transaction.set_rollback(True)
        self._reportar(options["dry_run"], estatus, saldo)

    # --- Cuentas ------------------------------------------------------------

    def _cuentas(self, adeudos):
        """Crea las cuentas que faltan; devuelve {id de la compra en scv_web:
        pk de su cuenta}."""
        ya = set(CuentaPorPagar.objects.filter(orden_compra__id_legado__isnull=False).values_list(
            "orden_compra__id_legado", flat=True
        ))
        nuevas = []
        for fila in adeudos:
            id_compra = int(fila["id_compra"])
            if id_compra in ya:
                self.stats["cuentas_ya"] += 1
                continue
            orden = self.compras.get(id_compra)
            if orden is None:
                self.stats["sin_compra"] += 1
                continue
            importe = decimal(fila["importe"])
            if fila["estado"] != "ACTIVO" or not importe or importe <= 0:
                self.stats["adeudo_no_activo"] += 1
                continue
            emision = scv_web.fecha_hora(fila["fecha"]).date()
            nuevas.append(CuentaPorPagar(
                folio=f"CXP-L{fila['id']}", slug=f"cxp-l{fila['id']}", id_legado=int(fila["id"]),
                orden_compra_id=orden, monto_total=importe, fecha_emision=emision,
                fecha_vencimiento=max(scv_web.fecha_hora(fila["vencimiento"]).date(), emision),
                observaciones=f"Importada de scv_web (adeudo {fila['id']}).",
            ))
        CuentaPorPagar.objects.bulk_create(nuevas, batch_size=LOTE)
        self.stats["cuentas"] = len(nuevas)
        return dict(CuentaPorPagar.objects.filter(orden_compra__id_legado__isnull=False).values_list(
            "orden_compra__id_legado", "pk"
        ))

    # --- Pagos --------------------------------------------------------------

    def _forma_y_referencia(self, fila):
        """(pk de la forma de pago, número de referencia, observación). La
        referencia de scv_web solo va en el número de cheque o nota de
        crédito, como lo pide Pago; en los demás queda en la observación."""
        if "NOTA DE CR" in texto(fila["metodo"]).upper():
            clave = Pago.CLAVE_COMPENSACION
        else:
            clave = texto(fila["clave_sat"]) or "99"
        forma = self.formas.get(clave) or self.formas["99"]
        referencia = texto(fila["referencia"], 50)
        if clave in (Pago.CLAVE_CHEQUE, Pago.CLAVE_COMPENSACION):
            return forma, referencia, "Pago importado de scv_web."
        nota = f"Pago importado de scv_web ({texto(fila['metodo'])}" + (f", referencia {referencia})." if referencia else ").")
        return forma, "", nota

    def _pagos(self, aplicaciones, cuentas, compras_exportadas):
        ya = {i: (pk, activo) for i, pk, activo in Pago.objects.exclude(id_legado=None).values_list(
            "id_legado", "pk", "is_active"
        )}
        recibos = dict(ReciboPago.objects.exclude(id_legado=None).values_list("id_legado", "pk"))
        numero = (ReciboPago.objects.aggregate(Max("numero"))["numero__max"] or 0) + 1
        exportados, nuevos_recibos, nuevos_pagos = set(), {}, []
        cambios = {True: [], False: []}
        for fila in aplicaciones:
            id_detalle, id_pago, id_compra = int(fila["id"]), int(fila["id_pago"]), int(fila["id_compra"])
            exportados.add(id_detalle)
            activo = fila["estado"] == "ACTIVO"
            if id_detalle in ya:
                self.stats["pagos_ya"] += 1
                pk, estaba_activo = ya[id_detalle]
                if estaba_activo != activo:
                    cambios[activo].append(pk)
                continue
            cuenta = cuentas.get(id_compra)
            monto = decimal(fila["importe"])
            if cuenta is None or not monto or monto <= 0:
                self.stats["pagos_sin_cuenta"] += 1
                continue
            forma, referencia, nota = self._forma_y_referencia(fila)
            fecha = scv_web.fecha_hora(fila["fecha"]).date()
            if id_pago not in recibos and id_pago not in nuevos_recibos:
                nuevos_recibos[id_pago] = ReciboPago(
                    folio=f"REC-L{id_pago}", slug=f"rec-l{id_pago}", id_legado=id_pago,
                    numero=numero + len(nuevos_recibos), proveedor_id=self.proveedores[id_compra],
                    fecha_pago=fecha, forma_pago_id=forma, numero_referencia=referencia, observaciones=nota,
                )
            nuevos_pagos.append((id_pago, Pago(
                folio=f"PAG-L{id_detalle}", slug=f"pag-l{id_detalle}", id_legado=id_detalle,
                cuenta_por_pagar_id=cuenta, fecha_pago=fecha, monto_pagado=monto, forma_pago_id=forma,
                numero_referencia=referencia, observaciones=nota, is_active=activo,
            )))

        ReciboPago.objects.bulk_create(nuevos_recibos.values(), batch_size=LOTE)
        recibos.update((r.id_legado, r.pk) for r in nuevos_recibos.values())
        for id_pago, pago in nuevos_pagos:
            pago.recibo_id = recibos[id_pago]
        Pago.objects.bulk_create([p for _, p in nuevos_pagos], batch_size=LOTE)
        self.stats["recibos"], self.stats["pagos"] = len(nuevos_recibos), len(nuevos_pagos)

        for activo, pks in cambios.items():
            Pago.objects.filter(pk__in=pks).update(is_active=activo)
        self.stats["activados"], self.stats["desactivados"] = len(cambios[True]), len(cambios[False])

        # Los que dejaron de exportarse se cancelaron en scv_web; solo se
        # buscan entre las compras de la exportación.
        cancelados = Pago.objects.filter(
            id_legado__isnull=False, cuenta_por_pagar__orden_compra__id_legado__in=compras_exportadas,
        ).exclude(id_legado__in=exportados)
        self.stats["quitados"] = cancelados.delete()[0]
        ReciboPago.objects.filter(id_legado__isnull=False, pagos__isnull=True).delete()

    # --- Estatus ------------------------------------------------------------

    def _estatus(self):
        """Pagada, parcial o pendiente según los pagos activos, como
        CuentaPorPagar.actualizar_estatus, para todas las cuentas importadas.
        Devuelve ({estatus: cuántas}, saldo pendiente total)."""
        Estatus = CuentaPorPagar.Estatus
        pagado = {
            fila["cuenta_por_pagar"]: (fila["pagado"] or CERO) + (fila["descuento"] or CERO)
            for fila in Pago.objects.filter(cuenta_por_pagar__id_legado__isnull=False, is_active=True)
            .values("cuenta_por_pagar").annotate(pagado=Sum("monto_pagado"), descuento=Sum("monto_descuento"))
        }
        por_estatus, saldo_total = {}, CERO
        cuentas = CuentaPorPagar.objects.exclude(id_legado=None).exclude(estatus=Estatus.CANCELADA)
        for pk, monto in cuentas.values_list("pk", "monto_total"):
            abonado = pagado.get(pk, CERO)
            saldo = monto - abonado
            if saldo <= 0:
                estatus = Estatus.PAGADA
            else:
                estatus = Estatus.PARCIAL if abonado > 0 else Estatus.PENDIENTE
                saldo_total += saldo
            por_estatus.setdefault(estatus, []).append(pk)
        for estatus, pks in por_estatus.items():
            for inicio in range(0, len(pks), 5000):
                CuentaPorPagar.objects.filter(pk__in=pks[inicio:inicio + 5000]).update(estatus=estatus)
        return {estatus: len(pks) for estatus, pks in por_estatus.items()}, saldo_total

    # --- Reporte ------------------------------------------------------------

    def _reportar(self, dry_run, estatus, saldo):
        s = self.stats
        if dry_run:
            self.stdout.write(self.style.WARNING("Dry-run: se hizo todo y se deshizo, no quedó nada escrito."))
        self.stdout.write(self.style.SUCCESS(
            f"Cuentas por pagar nuevas={s['cuentas']:,} (ya importadas: {s['cuentas_ya']:,}) · "
            f"recibos de pago nuevos={s['recibos']:,} · pagos nuevos={s['pagos']:,} (ya importados: {s['pagos_ya']:,})"
        ))
        self.stdout.write(
            f"Pagos activados={s['activados']} desactivados={s['desactivados']} "
            f"quitados por cancelados en scv_web={s['quitados']}"
        )
        self.stdout.write(
            "Estatus de las cuentas importadas: "
            + ", ".join(f"{CuentaPorPagar.Estatus(e).label}={n:,}" for e, n in sorted(estatus.items()))
            + f" · saldo pendiente=${saldo:,.2f}"
        )
        self.stdout.write(
            f"Omitidos: adeudos de compras que no están en sitordillo={s['sin_compra']} · "
            f"adeudos cancelados o en cero={s['adeudo_no_activo']} · pagos sin cuenta o en cero={s['pagos_sin_cuenta']}"
        )

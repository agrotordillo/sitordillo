"""Pone los consecutivos de folio de cada punto de venta donde se quedó el
sistema anterior (scv_web), para que la numeración siga sin huecos ni
choques: LERDO caja 01 sigue en 0101V711280, etc.

Para cada caja con serie (número de sucursal en folios + número de caja,
ver PuntoVenta.serie) y cada tipo (C, P, V, R, D) toma el mayor de:

- el consecutivo que ya tiene (nunca se regresa),
- el número más alto ya registrado aquí con esa serie (ventas y
  devoluciones importadas, cotizaciones y pedidos),
- el `ultimo_numero_*` de la tabla punto_venta de scv_web, si se da
  --catalogo (catalogos/punto_venta.sql de exportar_scv_web). Es el dato
  exacto: incluye los números que se gastaron en documentos cancelados.

Se corre al pasar a producción, después de la última importación y con
scv_web ya cerrado. Sin --aplicar solo muestra lo que haría.
"""

import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.cotizaciones.models import Cotizacion
from apps.pedidos.models import Pedido
from apps.products.models import PuntoVenta
from apps.ventas.models import DevolucionCliente, Venta

# Tipo de folio -> (modelo, campo con el folio) donde se busca el número
# más alto ya registrado con esa serie.
REGISTRADOS = {
    "cotizacion": (Cotizacion, "numero_documento"),
    "pedido": (Pedido, "numero_documento"),
    "venta": (Venta, "folio"),
    "remision": (Venta, "folio"),
    "devolucion": (DevolucionCliente, "folio"),
}


def leer_catalogo(ruta):
    """{serie: {letra: último número}} de los INSERT de punto_venta. Cada
    renglón trae, por tipo, la serie ('0101V') seguida de su último número
    (711279); se buscan esas parejas en vez de depender del orden de las
    columnas."""
    ultimos = {}
    texto = Path(ruta).read_text(encoding="utf-8", errors="replace")
    for renglon in re.findall(r"INSERT INTO `punto_venta` VALUES \((.*?)\);", texto):
        campos = [c.strip().strip("'") for c in re.split(r",(?=(?:[^']*'[^']*')*[^']*$)", renglon)]
        if len(campos) < 2:
            continue
        codigo = campos[1]
        por_letra = ultimos.setdefault(codigo, {})
        for i, campo in enumerate(campos[:-1]):
            if campo.startswith(codigo) and len(campo) == len(codigo) + 1 and campos[i + 1].isdigit():
                por_letra[campo[-1]] = int(campos[i + 1])
    return ultimos


def maximo_registrado(serie, letra, modelo, campo):
    patron = re.compile(rf"^{re.escape(serie)}{letra}(\d+)$")
    maximo = 0
    folios = modelo.objects.filter(**{f"{campo}__startswith": f"{serie}{letra}"}).values_list(campo, flat=True)
    for folio in folios.iterator(chunk_size=20000):
        coincide = patron.match(folio or "")
        if coincide:
            maximo = max(maximo, int(coincide.group(1)))
    return maximo


class Command(BaseCommand):
    help = "Ajusta los consecutivos de folio de cada punto de venta a donde se quedó scv_web."

    def add_arguments(self, parser):
        parser.add_argument("--catalogo", help="punto_venta.sql exportado de scv_web (opcional, recomendado).")
        parser.add_argument("--aplicar", action="store_true", help="Guarda los cambios; sin esto solo muestra.")

    def handle(self, *args, **options):
        legado = {}
        if options["catalogo"]:
            if not Path(options["catalogo"]).exists():
                raise CommandError(f"No existe {options['catalogo']}")
            legado = leer_catalogo(options["catalogo"])
            self.stdout.write(f"Catálogo de scv_web: {len(legado)} puntos de venta.")

        cambios = 0
        with transaction.atomic():
            puntos = PuntoVenta.objects.select_for_update().select_related("almacen").order_by(
                "almacen__codigo_folio", "numero"
            )
            for punto in puntos:
                serie = punto.serie
                if not serie:
                    self.stdout.write(self.style.WARNING(
                        f"  {punto.almacen.nombre} / {punto.nombre}: sin número de sucursal en folios, se omite."
                    ))
                    continue
                if legado and serie not in legado:
                    self.stdout.write(self.style.WARNING(f"  {serie} ({punto.nombre}): no existe en scv_web."))
                actualizar = []
                for tipo, (letra, campo) in PuntoVenta.TIPOS_FOLIO.items():
                    actual = getattr(punto, campo)
                    registrado = maximo_registrado(serie, letra, *REGISTRADOS[tipo])
                    anterior = legado.get(serie, {}).get(letra, 0)
                    nuevo = max(actual, registrado, anterior)
                    if nuevo != actual:
                        self.stdout.write(
                            f"  {serie}{letra} ({punto.almacen.nombre} / {punto.nombre}): {actual} -> {nuevo} "
                            f"(registrado {registrado}, scv_web {anterior or '-'}); siguiente {serie}{letra}{nuevo + 1}"
                        )
                        setattr(punto, campo, nuevo)
                        actualizar.append(campo)
                if actualizar:
                    cambios += len(actualizar)
                    punto.save(update_fields=[*actualizar, "updated_at"])
            if not options["aplicar"]:
                transaction.set_rollback(True)

        if options["aplicar"]:
            self.stdout.write(self.style.SUCCESS(f"Listo: {cambios} consecutivos ajustados."))
        else:
            self.stdout.write(f"{cambios} consecutivos por ajustar. Vuelve a correrlo con --aplicar para guardarlos.")

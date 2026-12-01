from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from apps.core.models import BaseAbstractModel

class Categoria(BaseAbstractModel):
    nombre = models.CharField(max_length=100, verbose_name="Nombre de la categoría", unique=True, error_messages={"unique": "Ya existe una %(model_name)s con este nombre."})
    descripcion = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Categoría"
        verbose_name_plural = "Categorías"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "CAT"
    
    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()

class Subcategoria(BaseAbstractModel):
    """Catálogo independiente, como Marca, Línea o Clase: ya no cuelga de
    una Categoría. El producto tiene su categoría y su subcategoría, cada
    una por separado."""

    nombre = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Nombre de la subcategoría",
        error_messages={"unique": "Ya existe una %(model_name)s con este nombre."},
    )
    descripcion = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Subcategoría"
        verbose_name_plural = "Subcategorías"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "SUB"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()


class Linea(BaseAbstractModel):
    nombre = models.CharField(
        max_length=100,
        verbose_name="Nombre de la línea",
        unique=True,
        error_messages={"unique": "Ya existe una %(model_name)s con este nombre."},
    )
    descripcion = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Línea"
        verbose_name_plural = "Líneas"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "LIN"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()


class Marca(BaseAbstractModel):
    nombre = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Nombre de la marca",
        error_messages={"unique": "Ya existe una %(model_name)s con este nombre."},
    )
    descripcion = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Marca"
        verbose_name_plural = "Marcas"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "MRC"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()


class Clase(BaseAbstractModel):
    nombre = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Nombre de la clase",
        error_messages={"unique": "Ya existe una %(model_name)s con este nombre."},
    )
    descripcion = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Clase"
        verbose_name_plural = "Clases"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "CLS"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()


class Almacen(BaseAbstractModel):
    class Tipo(models.TextChoices):
        CEDIS = "cedis", "CEDIS"
        SUCURSAL = "sucursal", "Sucursal"
        # Unidad que sale a ruta a entregar pedidos; al final del día
        # regresa lo que el cliente no compró (ver
        # MovimientoAlmacen.Concepto.SALIDA_DEVOLUCION_MOVIL).
        MOVIL = "movil", "Móvil"

    nombre = models.CharField(max_length=200)
    tipo = models.CharField(
        max_length=10,
        choices=Tipo.choices,
        default=Tipo.SUCURSAL,
        verbose_name="Tipo de almacén",
    )
    numero = models.PositiveSmallIntegerField(
        unique=True,
        verbose_name="Número de almacén",
        help_text="Identificador interno del almacén. Los folios de mostrador usan el número "
        "de sucursal en folios, no este.",
    )
    codigo_folio = models.CharField(
        max_length=2,
        blank=True,
        validators=[RegexValidator(r"^\d{2}$", "Deben ser 2 dígitos, p. ej. 01.")],
        verbose_name="Número de sucursal en folios",
        help_text="Los 2 dígitos con los que administración identifica a la sucursal en una nota "
        "(los mismos del sistema anterior: 01 LERDO, 02 BODEGA SUR...). Junto con el número de "
        "caja forman la serie de sus folios: 0101V..., 0101C...",
    )
    direccion = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Dirección",
        help_text="Se muestra en el ticket de venta impreso en esta sucursal.",
    )
    impresora_nombre = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Nombre de la impresora de tickets",
        help_text='Debe coincidir exactamente con el nombre de la impresora tal como '
        'quedó agregada en Windows (y como la ve QZ Tray en esa PC de caja).',
    )
    impresora_ancho_columnas = models.PositiveSmallIntegerField(
        default=40,
        verbose_name="Ancho de la impresora (columnas)",
        help_text="Caracteres por línea que soporta la impresora de esta sucursal "
        "(40 en las Epson TM-U220 de impacto).",
    )
    imprimir_ticket_automatico = models.BooleanField(
        default=False,
        verbose_name="Imprimir ticket automáticamente al cerrar la venta",
        help_text="Actívalo solo cuando ya se haya probado que QZ Tray y la impresora "
        "de esta sucursal funcionan correctamente.",
    )

    class Meta:
        verbose_name = "Almacén"
        verbose_name_plural = "Almacenes"
        ordering = ["nombre"]
        constraints = [
            models.UniqueConstraint(
                fields=["codigo_folio"],
                condition=~models.Q(codigo_folio=""),
                name="alm_codigo_folio_unico",
                violation_error_message="Otra sucursal ya usa ese número en sus folios.",
            ),
            models.UniqueConstraint(
                fields=["tipo"],
                condition=models.Q(tipo="cedis"),
                name="unico_cedis",
            ),
        ]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "ALM"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()

    def clean(self):
        super().clean()
        if self.tipo == self.Tipo.CEDIS:
            ya_existe = Almacen.objects.filter(tipo=self.Tipo.CEDIS).exclude(pk=self.pk).exists()
            if ya_existe:
                raise ValidationError({"tipo": "Ya existe un almacén CEDIS; solo puede haber uno."})

    def save(self, *args, **kwargs):
        # Una sucursal nueva sin número de folios toma su número de almacén
        # (2 dígitos) si nadie lo usa, para que pueda vender desde el primer
        # día; administración lo corrige en Almacenes si debe ser otro.
        if self.pk is None and self.tipo == self.Tipo.SUCURSAL and not self.codigo_folio and self.numero is not None:
            propuesto = f"{self.numero:02d}"
            if len(propuesto) == 2 and not Almacen.objects.filter(codigo_folio=propuesto).exists():
                self.codigo_folio = propuesto
        super().save(*args, **kwargs)


class PuntoVenta(BaseAbstractModel):
    """Caja o mostrador de una sucursal, de tipo "cobro" (cajas donde se
    recibe el pago) o "pedido" (mostradores donde se toma el pedido del
    cliente pero se cobra después en una caja). Cada uno lleva su propio
    turno (ver `Turno`): el de una caja permite cobrar; el de un mostrador,
    solo cotizar y levantar pedidos."""

    class Tipo(models.TextChoices):
        COBRO = "cobro", "Cobro"
        PEDIDO = "pedido", "Pedido"

    almacen = models.ForeignKey(
        Almacen,
        on_delete=models.PROTECT,
        related_name="puntos_venta",
        verbose_name="Almacén",
    )
    codigo = models.CharField(max_length=20, verbose_name="Código")
    numero = models.PositiveSmallIntegerField(
        verbose_name="Número de caja",
        help_text="Los 2 dígitos que, junto con el número de sucursal en folios, forman la serie de "
        "esta caja (01 = caja principal, como en el sistema anterior).",
    )
    nombre = models.CharField(max_length=200, verbose_name="Nombre")
    tipo = models.CharField(
        max_length=10,
        choices=Tipo.choices,
        default=Tipo.COBRO,
        verbose_name="Tipo de punto de venta",
    )
    consecutivo_cotizacion = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name="Último consecutivo de cotización usado",
    )
    consecutivo_pedido = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name="Último consecutivo de pedido usado",
    )
    consecutivo_venta = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name="Último consecutivo de nota de venta usado",
    )
    consecutivo_remision = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name="Último consecutivo de remisión usado",
    )
    consecutivo_devolucion = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name="Último consecutivo de devolución usado",
    )

    class Meta:
        verbose_name = "Punto de venta"
        verbose_name_plural = "Puntos de venta"
        ordering = ["almacen", "codigo"]
        constraints = [
            models.UniqueConstraint(fields=["almacen", "codigo"], name="unico_codigo_por_almacen"),
            models.UniqueConstraint(fields=["almacen", "numero"], name="unico_numero_por_almacen"),
        ]
        indexes = [
            models.Index(fields=["almacen"]),
        ]

    def __str__(self):
        return f"{self.codigo} · {self.nombre} ({self.almacen.nombre})"

    def get_folio_prefix(self):
        return "PDV"

    def get_slug_source(self):
        return f"{self.almacen_id}-{self.codigo}"

    @property
    def display_name(self):
        return self.__str__()

    def clean(self):
        super().clean()
        if self.almacen_id and self.almacen.tipo != Almacen.Tipo.SUCURSAL:
            raise ValidationError({"almacen": "Los puntos de venta solo se configuran para sucursales, no para el CEDIS."})

    # Igual que el sistema anterior (scv_web): folio = serie de la caja +
    # letra del tipo de documento + consecutivo propio de esa caja y tipo,
    # sin ceros a la izquierda y sin reiniciarse nunca (ej. 0101V711280).
    # Los números se gastan aunque el documento se cancele después.
    TIPOS_FOLIO = {
        "cotizacion": ("C", "consecutivo_cotizacion"),
        "pedido": ("P", "consecutivo_pedido"),
        "venta": ("V", "consecutivo_venta"),
        "remision": ("R", "consecutivo_remision"),
        "devolucion": ("D", "consecutivo_devolucion"),
    }

    @property
    def serie(self):
        """Número de sucursal en folios + número de caja, p. ej. "0101"; vacío
        si la sucursal todavía no tiene su número de folios."""
        if not self.almacen.codigo_folio:
            return ""
        return f"{self.almacen.codigo_folio}{self.numero:02d}"

    def tomar_siguiente_folio(self, tipo, existe=None):
        """Incrementa el consecutivo de `tipo` (ver TIPOS_FOLIO) de este punto
        de venta y regresa el folio armado. Debe llamarse con la fila ya
        bloqueada (select_for_update) dentro de la misma transacción que
        guarda el documento, para que dos documentos simultáneos de esta caja
        nunca reciban el mismo número. `existe(folio)` -opcional- dice si ese
        folio ya está ocupado (p. ej. por uno importado del sistema anterior
        antes de sincronizar los consecutivos): se salta al siguiente, igual
        que el reintento de scv_web."""
        letra, campo = self.TIPOS_FOLIO[tipo]
        if not self.serie:
            raise ValidationError(
                f"La sucursal {self.almacen.nombre} no tiene su número de sucursal en folios; "
                "configúralo en Almacenes antes de registrar documentos."
            )
        while True:
            setattr(self, campo, getattr(self, campo) + 1)
            folio = f"{self.serie}{letra}{getattr(self, campo)}"
            if existe is None or not existe(folio):
                break
        self.save(update_fields=[campo, "updated_at", "updated_by"])
        return folio

    def tomar_siguiente_folio_cotizacion(self):
        from apps.cotizaciones.models import Cotizacion

        return self.tomar_siguiente_folio(
            "cotizacion", existe=lambda f: Cotizacion.objects.filter(numero_documento=f).exists()
        )

    def tomar_siguiente_folio_pedido(self):
        from apps.pedidos.models import Pedido

        return self.tomar_siguiente_folio("pedido", existe=lambda f: Pedido.objects.filter(numero_documento=f).exists())


class Turno(BaseAbstractModel):
    """Apertura y cierre de un turno de un punto de venta: quién estuvo a
    cargo y en qué rango de horas. Es obligatorio para operar en mostrador
    o caja -de aquí sale la sucursal de la operación, ya no la elige quien
    la captura (ver `products.services.turno_abierto_de`)-, y lo que
    permite depende del tipo de punto de venta:

    - Cobro (una caja): cobrar ventas (directas o convirtiendo una
      cotización/pedido), levantar cotizaciones y pedidos, y ligarle los
      gastos que se pagan mientras esa caja opera (ver `gastos.Gasto.turno`).
    - Pedido (un mostrador): solo levantar cotizaciones y pedidos; nunca
      cobrar. Así mostrador y caja trabajan cada quien con su propio turno
      sin estorbarse (un solo turno abierto por punto de venta).

    Quién puede abrir turno en cada tipo lo decide su rol (ver
    `products.services.tipos_punto_venta_de`), asignado desde la
    administración de usuarios.

    Se ata a la caja, no a la sucursal completa: así una misma sucursal
    puede operar con más de una caja abierta a la vez (cada una con su
    propio cajero), aunque hoy en la práctica solo se use una por
    sucursal. Por ahora es solo el registro de apertura/cierre -sin fondo
    de caja ni arqueo, que sigue siendo una fase futura del punto de
    venta-."""

    class Estatus(models.TextChoices):
        ABIERTO = "abierto", "Abierto"
        CERRADO = "cerrado", "Cerrado"

    punto_venta = models.ForeignKey(
        "PuntoVenta",
        on_delete=models.PROTECT,
        related_name="turnos",
        verbose_name="Punto de venta",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="turnos",
        verbose_name="Responsable del turno",
    )
    fecha = models.DateField(default=timezone.localdate, verbose_name="Fecha")
    hora_apertura = models.DateTimeField(auto_now_add=True, verbose_name="Apertura")
    hora_cierre = models.DateTimeField(null=True, blank=True, verbose_name="Cierre")
    estatus = models.CharField(
        max_length=10, choices=Estatus.choices, default=Estatus.ABIERTO, editable=False, verbose_name="Estatus"
    )
    observaciones = models.TextField(blank=True, verbose_name="Observaciones")

    class Meta:
        verbose_name = "Turno"
        verbose_name_plural = "Turnos"
        ordering = ["-fecha", "-hora_apertura"]
        constraints = [
            models.UniqueConstraint(
                fields=["punto_venta"],
                condition=models.Q(estatus="abierto"),
                name="trn_un_turno_abierto_por_punto_venta",
                # full_clean() la revisa antes de guardar: sin esto el
                # usuario veía el nombre técnico de la restricción (B27).
                violation_error_message="Este punto de venta ya tiene un turno abierto.",
            ),
        ]
        indexes = [
            models.Index(fields=["punto_venta"]),
            models.Index(fields=["fecha"]),
        ]

    def __str__(self):
        return f"Turno {self.folio} · {self.punto_venta.nombre} · {self.fecha:%d/%m/%Y}"

    def get_folio_prefix(self):
        return "TRN"

    def get_slug_source(self):
        return f"{self.punto_venta_id}-{self.fecha}-{self.uuid}"

    @property
    def display_name(self):
        return self.__str__()

    @property
    def almacen(self):
        """Atajo de solo lectura para el código que ya conocía Turno como
        "por sucursal" (p. ej. Gasto.turno en plantillas/__str__) -para
        filtrar en una consulta (`.filter(...)`) hay que usar
        `punto_venta__almacen`, esto no sirve ahí, solo para acceder al
        valor ya en memoria de una instancia."""
        return self.punto_venta.almacen

    @property
    def esta_abierto(self):
        return self.estatus == self.Estatus.ABIERTO

    @property
    def es_de_cobro(self):
        """Solo un turno de caja (Cobro) puede cobrar ventas; uno de
        mostrador (Pedido) solo levanta cotizaciones y pedidos."""
        return self.punto_venta.tipo == PuntoVenta.Tipo.COBRO

    def cerrar(self):
        if not self.esta_abierto:
            raise ValidationError("Este turno ya está cerrado.")
        self.hora_cierre = timezone.now()
        self.estatus = self.Estatus.CERRADO
        self.save()


class UnidadMedida(BaseAbstractModel):
    nombre = models.CharField(max_length=80, unique=True, verbose_name="Nombre de la unidad")
    abreviatura = models.CharField(max_length=10, unique=True, verbose_name="Abreviatura")

    class Meta:
        verbose_name = "Unidad de medida"
        verbose_name_plural = "Unidades de medida"
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre} ({self.abreviatura})"

    def get_folio_prefix(self):
        return "UMD"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()


class ListaPrecio(BaseAbstractModel):
    nombre = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Nombre de la lista de precios",
        error_messages={"unique": "Ya existe una %(model_name)s con este nombre."},
    )
    orden = models.PositiveIntegerField(default=0, verbose_name="Orden de despliegue")

    class Meta:
        verbose_name = "Lista de precios"
        verbose_name_plural = "Listas de precios"
        ordering = ["orden", "nombre"]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "LSP"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()


# Orden "canónico" en el que el sistema anterior mostraba las listas de
# precio de un producto: primero las 5 listas generales, luego los
# overrides por sucursal en este orden fijo (no es alfabético ni se puede
# derivar de ningún campo existente, es una convención de negocio).
# (posición, nombre de la lista, nombre del almacén del override o None
# para el precio general). Fuente única de verdad: la usan tanto
# apps.products.management.commands.import_legacy_productos (para saber
# qué overrides crear) como ProductoPrecioBaseFormSet (para ordenar la
# pantalla de Precios de un producto igual que se veía en el sistema
# anterior, en vez de un orden arbitrario cuando dos filas comparten la
# misma lista de precios).
#
# Las posiciones 8 y 9 (en el sistema anterior "CEDIS" y "MAYOREO
# BODEGA") son del almacén CEDIS, que se identifica por su tipo y no por
# su nombre (ALMACEN_CEDIS): se llamaba "BODEGA SUR", se renombró a
# "CEDIS BODEGA SUR" y luego se dio de alta una sucursal nueva llamada
# "BODEGA SUR", así que buscarlo por nombre apuntaba a la sucursal.
ALMACEN_CEDIS = "CEDIS"
LISTA_PRECIO_NOMBRES_GENERALES = ["PUBLICO", "MEDIO MAYOREO", "MAYOREO", "SUB DISTRIBUIDOR", "PROMOCION"]
PRECIO_POSICIONES = [
    (1, "PUBLICO", None),
    (2, "MEDIO MAYOREO", None),
    (3, "MAYOREO", None),
    (4, "SUB DISTRIBUIDOR", None),
    (5, "PROMOCION", None),
    (6, "PUBLICO", "IQUINUAPA"),
    (7, "PUBLICO", "HUIMANGUILLO"),
    (8, "PUBLICO", ALMACEN_CEDIS),
    (9, "MAYOREO", ALMACEN_CEDIS),
]


def redondear_precio_venta(valor):
    """Redondea un precio de venta CALCULADO (nunca uno capturado a mano)
    hacia arriba al múltiplo de $0.50 más cercano -nunca hacia abajo, para
    no perder margen-: 7.32 y 7.51 suben a 7.50 y 8.00 respectivamente;
    7.00 y 7.50 se quedan igual porque ya son múltiplos de $0.50. Se usa
    únicamente al recalcular el precio desde el % de utilidad o desde el
    costo del producto (ver Producto._recalcular_precios_por_utilidad y
    static/js/modules/forms/precio-lista-calc.js, misma regla en ambos
    lados); un precio con impuesto capturado directamente en la pantalla
    de Precios se respeta tal cual, sin forzar este redondeo."""
    subido = (valor / Decimal("0.50")).to_integral_value(rounding=ROUND_CEILING) * Decimal("0.50")
    return subido.quantize(Decimal("0.01"))


class Producto(BaseAbstractModel):
    class TipoProducto(models.TextChoices):
        PRODUCTO = "producto", "Producto"
        SERVICIO = "servicio", "Servicio"
        INSUMO = "insumo", "Insumo"
        PAQUETE = "paquete", "Paquete/Combo"

    class TipoIVA(models.TextChoices):
        GRAVADO = "gravado", "Gravado"
        EXENTO = "exento", "Exento"

    class Costeo(models.TextChoices):
        MANUAL = "manual", "Manual"
        ULTIMO = "ultimo", "Último costo"
        PROMEDIO = "promedio", "Costo promedio"

    nombre = models.CharField(max_length=200, verbose_name="Nombre del producto")
    sku = models.CharField(max_length=30, unique=True, verbose_name="SKU")
    codigo_barras = models.CharField(max_length=50, unique=True, blank=True, null=True, verbose_name="Código de barras")
    marca = models.ForeignKey(
        Marca,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Marca",
    )
    proveedor = models.ForeignKey(
        "proveedores.Proveedor",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Proveedor",
    )
    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Categoría",
    )
    subcategoria = models.ForeignKey(
        Subcategoria,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Subcategoría",
    )
    linea = models.ForeignKey(
        Linea,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Línea",
    )
    clase = models.ForeignKey(
        Clase,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Clase",
    )
    tipo = models.CharField(
        max_length=20,
        choices=TipoProducto.choices,
        default=TipoProducto.PRODUCTO,
        verbose_name="Tipo de producto",
    )
    unidad_medida = models.ForeignKey(
        UnidadMedida,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Unidad de medida",
    )
    # Unidad auxiliar del sistema anterior: el contenido de cada presentación
    # (p. ej. 1 PIEZA = 100 ML, 1 SACO = 40 KG), que es como se identifica
    # el producto en el negocio. Se importa del legado
    # (id_unidad_medida_auxiliar, factor_unidad_medida_auxiliar,
    # control_auxiliar, ver import_legacy_productos).
    unidad_medida_auxiliar = models.ForeignKey(
        UnidadMedida,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="productos_auxiliar",
        verbose_name="Unidad de medida auxiliar",
        help_text="Unidad del contenido de cada presentación (ML, KG, GR, LITRO, etc.).",
    )
    factor_unidad_auxiliar = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Factor de unidad auxiliar",
        help_text="Cuántas unidades auxiliares trae una unidad del producto (p. ej. 100 para un frasco de 100 ML).",
    )
    control_auxiliar = models.BooleanField(
        default=False,
        verbose_name="Se controla en unidad auxiliar",
        help_text="Dato del sistema anterior; hoy es solo informativo.",
    )
    almacen = models.ForeignKey(
        Almacen,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="paquetes",
        verbose_name="Sucursal (solo para paquetes)",
        help_text="La sucursal que arma este paquete/combo. Solo aplica cuando el tipo es Paquete/Combo.",
    )
    clave_prod_serv_sat = models.ForeignKey(
        "fiscal.ClaveProdServSAT",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Clave de producto o servicio SAT",
        help_text="Requerida para poder facturar este producto (CFDI).",
    )
    clave_unidad_sat = models.ForeignKey(
        "fiscal.ClaveUnidadSAT",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="productos",
        verbose_name="Clave de unidad SAT",
        help_text="Requerida para poder facturar este producto (CFDI).",
    )
    tipo_iva = models.CharField(
        max_length=10,
        choices=TipoIVA.choices,
        default=TipoIVA.GRAVADO,
        verbose_name="IVA",
    )
    tasa_iva = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("16.00"),
        verbose_name="Tasa de IVA (%)",
        help_text="Solo aplica cuando el IVA es Gravado; varía según el producto (16%, 8% zona fronteriza, etc.).",
    )
    aplica_ieps = models.BooleanField(default=False, verbose_name="Aplica IEPS")
    tasa_ieps = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Tasa de IEPS (%)",
    )
    descripcion = models.TextField(blank=True, verbose_name="Descripción")
    notas = models.TextField(blank=True, verbose_name="Notas")
    costeo = models.CharField(
        max_length=10,
        choices=Costeo.choices,
        default=Costeo.MANUAL,
        verbose_name="Método de costeo",
        help_text="Cómo se actualiza el costo del producto a partir de las compras.",
    )
    precio_costo = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal("0.0000"), verbose_name="Precio de costo")
    precio_venta = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), verbose_name="Precio de venta")
    stock_minimo = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), verbose_name="Stock mínimo")
    stock_maximo = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), verbose_name="Stock máximo")
    peso = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Peso (kg)")
    volumen = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Volumen (m³)")
    dias_reserva = models.PositiveIntegerField(
        default=0,
        verbose_name="Días de reserva",
        help_text="Días que tarda el proveedor en entregar después del pedido.",
    )
    codigo_proveedor = models.CharField(max_length=50, blank=True, verbose_name="Código de proveedor")
    imagen = models.ImageField(upload_to="productos/", null=True, blank=True, verbose_name="Imagen")

    class Meta:
        verbose_name = "Producto"
        verbose_name_plural = "Productos"
        ordering = ["nombre"]
        constraints = [
            models.UniqueConstraint(Lower("nombre"), name="unique_producto_nombre_ci"),
            models.CheckConstraint(condition=models.Q(precio_costo__gte=0), name="producto_precio_costo_no_negativo"),
            models.CheckConstraint(condition=models.Q(precio_venta__gte=0), name="producto_precio_venta_no_negativo"),
            models.CheckConstraint(condition=models.Q(stock_minimo__gte=0), name="producto_stock_minimo_no_negativo"),
            models.CheckConstraint(condition=models.Q(stock_maximo__gte=0), name="producto_stock_maximo_no_negativo"),
            models.CheckConstraint(condition=models.Q(stock_maximo__gte=models.F("stock_minimo")), name="producto_stock_maximo_mayor_igual_minimo"),
            models.CheckConstraint(condition=models.Q(tasa_iva__gte=0), name="producto_tasa_iva_no_negativa"),
            models.CheckConstraint(
                condition=models.Q(tasa_ieps__isnull=True) | models.Q(tasa_ieps__gte=0),
                name="producto_tasa_ieps_no_negativa",
            ),
            models.CheckConstraint(
                condition=models.Q(peso__isnull=True) | models.Q(peso__gte=0),
                name="producto_peso_no_negativo",
            ),
            models.CheckConstraint(
                condition=models.Q(volumen__isnull=True) | models.Q(volumen__gte=0),
                name="producto_volumen_no_negativo",
            ),
            models.CheckConstraint(
                condition=models.Q(factor_unidad_auxiliar__isnull=True) | models.Q(factor_unidad_auxiliar__gt=0),
                name="producto_factor_auxiliar_positivo",
            ),
        ]
        indexes = [
            models.Index(fields=["sku"]),
            models.Index(fields=["nombre"]),
            models.Index(fields=["marca"]),
            models.Index(fields=["proveedor"]),
            models.Index(fields=["categoria"]),
            models.Index(fields=["subcategoria"]),
            models.Index(fields=["linea"]),
            models.Index(fields=["clase"]),
            models.Index(fields=["tipo"]),
        ]

    def __str__(self):
        return f"{self.nombre} ({self.sku})"

    def get_folio_prefix(self):
        return "PDT"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()

    @property
    def es_paquete(self):
        return self.tipo == self.TipoProducto.PAQUETE

    @property
    def contenido_display(self):
        """Contenido de la presentación con su unidad auxiliar, p. ej.
        "100 ML" o "0.5 KG"; vacío si no tiene unidad auxiliar o factor."""
        if not self.unidad_medida_auxiliar_id or not self.factor_unidad_auxiliar:
            return ""
        factor = self.factor_unidad_auxiliar.normalize()
        texto = f"{factor:f}"
        return f"{texto} {self.unidad_medida_auxiliar.abreviatura or self.unidad_medida_auxiliar.nombre}"

    def clean(self):
        super().clean()
        if self.factor_unidad_auxiliar is not None and self.factor_unidad_auxiliar <= 0:
            raise ValidationError({"factor_unidad_auxiliar": "El factor debe ser mayor a cero, o déjalo vacío."})
        if self.factor_unidad_auxiliar and not self.unidad_medida_auxiliar_id:
            raise ValidationError({"unidad_medida_auxiliar": "Indica la unidad auxiliar de ese factor."})
        if self.unidad_medida_auxiliar_id and not self.factor_unidad_auxiliar:
            raise ValidationError({"factor_unidad_auxiliar": "Indica cuántas unidades auxiliares trae el producto."})
        if self.precio_costo < 0:
            raise ValidationError({"precio_costo": "El precio de costo no puede ser negativo."})
        if self.precio_venta < 0:
            raise ValidationError({"precio_venta": "El precio de venta no puede ser negativo."})
        if self.stock_minimo < 0:
            raise ValidationError({"stock_minimo": "El stock mínimo no puede ser negativo."})
        if self.stock_maximo < 0:
            raise ValidationError({"stock_maximo": "El stock máximo no puede ser negativo."})
        if self.stock_maximo < self.stock_minimo:
            raise ValidationError({"stock_maximo": "El stock máximo debe ser mayor o igual al stock mínimo."})

        if self.tipo == self.TipoProducto.PAQUETE:
            if not self.almacen_id:
                raise ValidationError({"almacen": "Indica la sucursal que arma este paquete."})
            if self.almacen.tipo != Almacen.Tipo.SUCURSAL:
                raise ValidationError({"almacen": "Un paquete solo puede pertenecer a una sucursal, no al CEDIS."})
        elif self.almacen_id:
            raise ValidationError({"almacen": "Solo los paquetes/combos pueden pertenecer a una sucursal."})

        if self.tipo_iva == self.TipoIVA.EXENTO:
            self.tasa_iva = Decimal("0.00")
        elif self.tasa_iva is None or self.tasa_iva < 0:
            # Gravado admite tasa 0% ("tasa cero", Art. 2-A LIVA: productos
            # agropecuarios, veterinarios, etc.) — distinto de Exento.
            raise ValidationError({"tasa_iva": "Indica la tasa de IVA para un producto gravado."})

        if self.aplica_ieps:
            if not self.tasa_ieps or self.tasa_ieps <= 0:
                raise ValidationError({"tasa_ieps": "Indica la tasa de IEPS."})
        elif self.tasa_ieps:
            raise ValidationError({"aplica_ieps": "Activa 'Aplica IEPS' antes de definir su tasa."})

    # No es un campo: decide si al guardar un costo distinto se recalculan
    # las listas de precio con % de utilidad. Por default sí (botón
    # "Actualizar precio de costo" de compras, importador --sync); la
    # edición del producto lo apaga cuando el usuario responde "No" en la
    # confirmación (ver ProductUpdateView.form_valid).
    recalcular_precios_lista = True

    def save(self, *args, **kwargs):
        costo_anterior = None
        if self.pk:
            costo_anterior = (
                Producto.objects.filter(pk=self.pk).values_list("precio_costo", flat=True).first()
            )
        super().save(*args, **kwargs)
        if self.recalcular_precios_lista and costo_anterior is not None and costo_anterior != self.precio_costo:
            self._recalcular_precios_por_utilidad()

    def _recalcular_precios_por_utilidad(self):
        """Cuando cambia el costo del producto, recalcula el precio de cada
        lista que tenga un % de utilidad guardado (precio_sin_impuesto =
        costo * (1 + utilidad% / 100)), redondeado hacia arriba al múltiplo
        de $0.50 más cercano (ver redondear_precio_venta). Las filas sin %
        de utilidad son precio manual y no se tocan. Al final, el precio de
        venta general del producto toma el de Público (ver
        sincronizar_precio_venta_con_publico)."""
        for precio in self.precios.filter(utilidad_pct__isnull=False):
            precio.producto = self
            factor = (Decimal("1") + precio._tasa_ieps) * (Decimal("1") + precio._tasa_iva)
            precio_sin_impuesto = self.precio_costo * (Decimal("1") + precio.utilidad_pct / Decimal("100"))
            precio.precio_con_impuesto = redondear_precio_venta(precio_sin_impuesto * factor)
            precio.save(update_fields=["precio_con_impuesto"])
        self.sincronizar_precio_venta_con_publico()

    def sincronizar_precio_venta_con_publico(self):
        """Iguala Producto.precio_venta (el precio de venta general, respaldo
        cuando un cliente no tiene precio en su lista) al precio general de
        la lista Público, si el producto lo tiene. Se llama cada vez que se
        actualizan los precios de lista: al recalcularlos por cambio de
        costo y al guardar la pantalla de Precios. Usa update() para no
        volver a disparar save() (y con él, otro recálculo)."""
        publico = (
            self.precios.filter(lista_precio__nombre="PUBLICO", almacen__isnull=True)
            .values_list("precio_con_impuesto", flat=True)
            .first()
        )
        if publico is None or publico == self.precio_venta:
            return
        Producto.objects.filter(pk=self.pk).update(precio_venta=publico)
        self.precio_venta = publico


class PaqueteComponente(BaseAbstractModel):
    """Producto (tipo=paquete) y los productos reales que lo componen.
    El paquete se vende como una sola línea; al momento de la venta se
    descuenta inventario de cada componente, no del paquete en sí."""

    paquete = models.ForeignKey(
        Producto,
        on_delete=models.CASCADE,
        related_name="componentes",
        verbose_name="Paquete",
    )
    producto_componente = models.ForeignKey(
        Producto,
        on_delete=models.PROTECT,
        related_name="usado_en_paquetes",
        verbose_name="Producto componente",
    )
    cantidad = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Cantidad por paquete")

    class Meta:
        verbose_name = "Componente de paquete"
        verbose_name_plural = "Componentes de paquete"
        ordering = ["paquete", "producto_componente__nombre"]
        constraints = [
            models.UniqueConstraint(fields=["paquete", "producto_componente"], name="unico_componente_por_paquete"),
            models.CheckConstraint(condition=models.Q(cantidad__gt=0), name="paquete_componente_cantidad_positiva"),
        ]
        indexes = [
            models.Index(fields=["paquete"]),
            models.Index(fields=["producto_componente"]),
        ]

    def __str__(self):
        return f"{self.producto_componente.nombre} x{self.cantidad} (en {self.paquete.nombre})"

    def get_folio_prefix(self):
        return "PQC"

    def get_slug_source(self):
        return f"{self.paquete_id}-{self.producto_componente_id}-{self.uuid}"

    @property
    def display_name(self):
        return self.__str__()

    def clean(self):
        super().clean()
        if self.paquete_id and self.paquete.tipo != Producto.TipoProducto.PAQUETE:
            raise ValidationError({"paquete": "Este producto no es de tipo Paquete/Combo."})
        if self.producto_componente_id and self.producto_componente.tipo == Producto.TipoProducto.PAQUETE:
            raise ValidationError({
                "producto_componente": "Un paquete no puede tener como componente a otro paquete.",
            })
        if self.paquete_id and self.producto_componente_id and self.paquete_id == self.producto_componente_id:
            raise ValidationError({"producto_componente": "Un paquete no puede incluirse a sí mismo como componente."})
        if self.cantidad is not None and self.cantidad <= 0:
            raise ValidationError({"cantidad": "La cantidad debe ser mayor a cero."})


class ProductoPrecio(BaseAbstractModel):
    """Precio de un producto para una lista de precios y, opcionalmente,
    una sucursal específica. Si `almacen` es nulo el precio es general
    (aplica a cualquier sucursal); si se asigna, es un precio específico
    para esa sucursal que tiene prioridad sobre el general de la misma
    lista. `precio_con_impuesto` es la única fuente de verdad — sigue la
    misma convención que VentaDetalle.precio_unitario y
    facturacion.factura_service._desglosar_linea() (precio con impuestos
    incluidos, se desglosa hacia atrás). `utilidad_pct` es solo una
    referencia de captura, no se recalcula sola si cambia el costo."""

    producto = models.ForeignKey(
        Producto,
        on_delete=models.CASCADE,
        related_name="precios",
        verbose_name="Producto",
    )
    lista_precio = models.ForeignKey(
        ListaPrecio,
        on_delete=models.PROTECT,
        related_name="precios_producto",
        verbose_name="Lista de precios",
    )
    almacen = models.ForeignKey(
        Almacen,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="precios_producto",
        verbose_name="Sucursal",
        help_text="Si se deja vacío, el precio aplica a todas las sucursales.",
    )
    utilidad_pct = models.DecimalField(
        max_digits=7,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Porcentaje de utilidad",
    )
    precio_con_impuesto = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Precio de venta (con impuesto)")

    class Meta:
        verbose_name = "Precio de producto"
        verbose_name_plural = "Precios de producto"
        ordering = ["producto__nombre", "lista_precio__orden"]
        constraints = [
            models.UniqueConstraint(
                fields=["producto", "lista_precio", "almacen"],
                condition=models.Q(almacen__isnull=False),
                name="unico_precio_por_lista_y_sucursal",
            ),
            models.UniqueConstraint(
                fields=["producto", "lista_precio"],
                condition=models.Q(almacen__isnull=True),
                name="unico_precio_por_lista_general",
            ),
            models.CheckConstraint(condition=models.Q(precio_con_impuesto__gte=0), name="producto_precio_con_impuesto_no_negativo"),
        ]
        indexes = [
            models.Index(fields=["producto"]),
            models.Index(fields=["lista_precio"]),
            models.Index(fields=["almacen"]),
        ]

    def __str__(self):
        sucursal = f" ({self.almacen.nombre})" if self.almacen_id else ""
        return f"{self.producto.nombre} · {self.lista_precio.nombre}{sucursal}: {self.precio_con_impuesto}"

    def get_folio_prefix(self):
        return "PPR"

    def get_slug_source(self):
        return f"{self.producto_id}-{self.lista_precio_id}-{self.almacen_id or 'gral'}-{self.uuid}"

    @property
    def display_name(self):
        return self.__str__()

    @property
    def _tasa_iva(self):
        return (self.producto.tasa_iva / Decimal("100")) if self.producto.tipo_iva == Producto.TipoIVA.GRAVADO else Decimal("0")

    @property
    def _tasa_ieps(self):
        return (self.producto.tasa_ieps / Decimal("100")) if self.producto.aplica_ieps and self.producto.tasa_ieps else Decimal("0")

    @property
    def precio_sin_impuesto(self):
        factor = (Decimal("1") + self._tasa_ieps) * (Decimal("1") + self._tasa_iva)
        return (self.precio_con_impuesto / factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def importe_ieps(self):
        return (self.precio_sin_impuesto * self._tasa_ieps).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def importe_iva(self):
        return ((self.precio_sin_impuesto + self.importe_ieps) * self._tasa_iva).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def importe_utilidad(self):
        return self.precio_sin_impuesto - self.producto.precio_costo

    def clean(self):
        super().clean()
        if self.precio_con_impuesto is not None and self.precio_con_impuesto < 0:
            raise ValidationError({"precio_con_impuesto": "El precio de venta no puede ser negativo."})


class ProductoStockSucursal(BaseAbstractModel):
    """Mínimo y máximo de existencia de un producto en UNA sucursal en
    particular -a diferencia de Producto.stock_minimo/stock_maximo, que
    son globales y no distinguen entre sucursales-. Es la base del
    análisis de surtimiento (ver inventario.views.surtimiento_views): qué
    producto está por debajo de su mínimo, en qué sucursal.

    No hace falta capturar esto para todos los productos -son miles-, solo
    para los que de verdad importa vigilar: el reporte de surtimiento solo
    alerta sobre las combinaciones producto+sucursal que sí tienen un
    registro aquí."""

    producto = models.ForeignKey(
        Producto,
        on_delete=models.CASCADE,
        related_name="stock_sucursales",
        verbose_name="Producto",
    )
    almacen = models.ForeignKey(
        Almacen,
        on_delete=models.CASCADE,
        related_name="stock_productos",
        verbose_name="Sucursal",
    )
    stock_minimo = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), verbose_name="Stock mínimo")
    stock_maximo = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), verbose_name="Stock máximo")

    class Meta:
        verbose_name = "Stock mínimo/máximo por sucursal"
        verbose_name_plural = "Stock mínimo/máximo por sucursal"
        ordering = ["producto__nombre", "almacen__nombre"]
        constraints = [
            models.UniqueConstraint(fields=["producto", "almacen"], name="unico_stock_por_producto_sucursal"),
            models.CheckConstraint(condition=models.Q(stock_minimo__gte=0), name="pss_stock_minimo_no_negativo"),
            models.CheckConstraint(condition=models.Q(stock_maximo__gte=0), name="pss_stock_maximo_no_negativo"),
            models.CheckConstraint(
                condition=models.Q(stock_maximo__gte=models.F("stock_minimo")),
                name="pss_stock_maximo_mayor_igual_minimo",
            ),
        ]
        indexes = [
            models.Index(fields=["producto"]),
            models.Index(fields=["almacen"]),
        ]

    def __str__(self):
        return f"{self.producto.nombre} · {self.almacen.nombre}"

    def get_folio_prefix(self):
        return "PSS"

    def get_slug_source(self):
        return f"{self.producto_id}-{self.almacen_id}"

    @property
    def display_name(self):
        return self.__str__()

    def clean(self):
        super().clean()
        if self.almacen_id and self.almacen.tipo != Almacen.Tipo.SUCURSAL:
            raise ValidationError({
                "almacen": "El stock mínimo/máximo por sucursal solo aplica a sucursales, no al CEDIS.",
            })
        if self.stock_minimo is not None and self.stock_minimo < 0:
            raise ValidationError({"stock_minimo": "El stock mínimo no puede ser negativo."})
        if (
            self.stock_minimo is not None
            and self.stock_maximo is not None
            and self.stock_maximo < self.stock_minimo
        ):
            raise ValidationError({"stock_maximo": "El stock máximo no puede ser menor al mínimo."})
import re
from decimal import ROUND_HALF_UP, Decimal
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from apps.core.models import BaseAbstractModel


def subtotal_de_linea(cantidad, precio_unitario, descuento):
    """Precio final de una línea de venta (con impuestos, ya con su % de
    descuento), redondeado al centavo. Es VentaDetalle.subtotal; aparte para
    los reportes que leen valores sueltos en vez de objetos."""
    bruto = (cantidad or Decimal("0")) * (precio_unitario or Decimal("0"))
    neto = bruto * (Decimal("1") - (descuento or Decimal("0")) / Decimal("100"))
    return neto.quantize(Decimal("0.01"))


def tasas_de_producto(tipo_iva, tasa_iva, aplica_ieps, tasa_ieps):
    """(IVA, IEPS) como fracción (0.16, 0.08) según la configuración fiscal
    del producto."""
    from apps.products.models import Producto

    iva = (tasa_iva / Decimal("100")) if tipo_iva == Producto.TipoIVA.GRAVADO else Decimal("0")
    ieps = (tasa_ieps / Decimal("100")) if aplica_ieps and tasa_ieps else Decimal("0")
    return iva, ieps


def importe_sin_impuesto_de_linea(subtotal, iva, ieps):
    """La base sin IVA/IEPS de un precio final con impuestos (misma fórmula
    que products.PrecioProducto.precio_sin_impuesto). Es
    VentaDetalle.importe_sin_impuesto."""
    factor = (Decimal("1") + ieps) * (Decimal("1") + iva)
    return (subtotal / factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class Venta(BaseAbstractModel):
    # Clave SAT c_FormaPago "99 - Por definir": la que se usa para una
    # venta a crédito (método de pago PPD) cuando todavía no se sabe cómo
    # se va a cobrar. Ver ventas.services.validar_venta_a_credito y
    # cobros.services.generar_cuenta_por_cobrar, que se disparan con ella.
    CLAVE_CREDITO = "99"
    # Clave SAT c_FormaPago "01 - Efectivo": la única forma de pago para la
    # que tiene sentido capturar cuánto entregó el cliente y calcular
    # cambio (ver Venta.efectivo_recibido/cambio y VentaPago.recibido/cambio).
    CLAVE_EFECTIVO = "01"

    cliente = models.ForeignKey(
        "clientes.Cliente",
        on_delete=models.PROTECT,
        related_name="ventas",
        verbose_name="Cliente",
    )
    almacen = models.ForeignKey(
        "products.Almacen",
        on_delete=models.PROTECT,
        related_name="ventas",
        verbose_name="Sucursal",
    )
    forma_pago = models.ForeignKey(
        "fiscal.FormaPago",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ventas",
        verbose_name="Forma de pago",
        help_text="Vacío cuando el cobro se dividió en varias formas de pago (ver Venta.pagos).",
    )
    turno = models.ForeignKey(
        "products.Turno",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ventas",
        verbose_name="Turno",
        help_text="El turno propio y abierto del usuario que cobró, tomado automáticamente "
        "(ver products.services.turno_abierto_de); de ahí también sale la sucursal de la venta.",
    )
    fecha_venta = models.DateTimeField(default=timezone.now, verbose_name="Fecha de venta")
    referencia_pago = models.CharField(
        max_length=50,
        blank=True,
        verbose_name="Referencia de pago",
        help_text="Solo cuando el cobro no se dividió (ver VentaPago.referencia para el caso dividido).",
    )
    efectivo_recibido = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Efectivo recibido",
        help_text="Solo cuando forma_pago es Efectivo; de aquí sale Venta.cambio.",
    )
    observaciones = models.TextField(blank=True, verbose_name="Observaciones")
    veces_impreso = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name="Veces impreso",
        help_text="Se incrementa cada vez que se abre el ticket para imprimirlo o reimprimirlo.",
    )
    factura_global = models.ForeignKey(
        "facturacion.FacturaGlobal",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ventas",
        verbose_name="Factura global",
        help_text="Venta a Público en general ya incluida en el cierre fiscal del turno "
        "(ver facturacion.FacturaGlobal); vacío si todavía no se cierra el turno o si el "
        "cliente pidió su propia factura (ver Venta.factura).",
    )
    es_remision = models.BooleanField(
        default=False,
        verbose_name="Es remisión",
        help_text="Sigue el mismo proceso que cualquier venta (descuenta inventario, se cobra "
        "igual), pero nunca tiene impacto fiscal: no se le genera factura individual ni entra "
        "a la factura global del turno, y se imprime como Nota de remisión en vez de ticket.",
    )
    id_legado = models.PositiveIntegerField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Clave en el sistema anterior",
        help_text="documento.id de scv_web cuando la venta es histórica (ver "
        "ventas.management.commands.import_legacy_ventas); vacío en las ventas registradas aquí. "
        "Una venta histórica no movió inventario ni generó cuenta por cobrar.",
    )
    sucursal_caja = models.ForeignKey(
        "products.Almacen",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="ventas_cobradas",
        verbose_name="Sucursal de la caja",
        help_text="Solo en ventas históricas: la sucursal del turno en que se cobró en scv_web. Difiere de "
        "`almacen` cuando la mercancía salió de un móvil (p. ej. MOVIL CLIENTES LERDO se cobra en las cajas "
        "de LERDO). Vacío en las ventas registradas aquí, donde `almacen` ya es la sucursal del turno. Ver "
        "Venta.sucursal_de_cobro.",
    )

    class Meta:
        verbose_name = "Venta"
        verbose_name_plural = "Ventas"
        ordering = ["-fecha_venta"]
        # Los análisis de ventas muestran costo y utilidad: no basta con
        # view_venta, que también tiene el cajero ("Ventas y Caja"). Ningún
        # grupo lo trae de inicio; lo asigna el administrador.
        permissions = [("view_analisis_ventas", "Puede ver los análisis de ventas")]
        indexes = [
            models.Index(fields=["cliente"]),
            models.Index(fields=["almacen"]),
            models.Index(fields=["fecha_venta"]),
        ]

    def __str__(self):
        return f"{self.folio} · {self.cliente.display_name}"

    def get_folio_prefix(self):
        return "VTA"

    def save(self, *args, **kwargs):
        # Folio como en el sistema anterior: serie de la caja del turno + V
        # (nota de venta) o R (remisión) + consecutivo, ver
        # PuntoVenta.tomar_siguiente_folio. Sin turno (ventas importadas, que
        # ya traen su folio) se queda el folio genérico de BaseAbstractModel.
        if self.pk is None and not self.folio and self.turno_id:
            from apps.products.models import PuntoVenta

            with transaction.atomic():
                punto_venta = (
                    PuntoVenta.objects.select_for_update()
                    .select_related("almacen")
                    .get(pk=self.turno.punto_venta_id)
                )
                self.folio = punto_venta.tomar_siguiente_folio(
                    "remision" if self.es_remision else "venta",
                    existe=lambda f: Venta.objects.filter(folio=f).exists(),
                )
        super().save(*args, **kwargs)

    def get_slug_source(self):
        return f"{self.folio}-{self.cliente_id}"

    @property
    def display_name(self):
        return self.__str__()

    @property
    def subtotal(self):
        return sum((detalle.subtotal for detalle in self.detalles.all()), Decimal("0.00"))

    @property
    def total(self):
        # Sin desglose de impuestos por ahora: se incorpora en la fase de Facturación.
        return self.subtotal

    @property
    def documento_mostrador(self):
        """La Cotización o el Pedido de mostrador del que salió esta venta,
        o None si se registró directa en caja. Quien lo levantó
        (`created_by`) es el vendedor de mostrador al que se le atribuye la
        venta en el ticket y en los reportes de comisiones."""
        return getattr(self, "cotizacion_origen", None) or getattr(self, "pedido_origen", None)

    @property
    def sucursal_de_cobro(self):
        """La sucursal en cuya caja se cobró: la que cuenta en las comisiones
        sobre toda la venta de una sucursal (ver Venta.sucursal_caja)."""
        return self.sucursal_caja or self.almacen

    @property
    def vendedor_mostrador(self):
        documento = self.documento_mostrador
        return documento.created_by if documento else None

    @property
    def pago_dividido(self):
        """El cobro se dividió en varias formas de pago (ver VentaPago) en
        vez de una sola -forma_pago queda vacío en ese caso, ver
        VentaCreateView.form_valid()-."""
        return self.forma_pago_id is None

    @property
    def forma_pago_texto(self):
        """Representación de una línea para ticket/CFDI: la descripción de
        `forma_pago` si el cobro fue con una sola, o el desglose de
        VentaPago separado por coma si se dividió."""
        if not self.pago_dividido:
            return self.forma_pago.descripcion
        return ", ".join(f"{p.forma_pago.descripcion} ${p.monto}" for p in self.pagos.all())

    @property
    def cambio(self):
        """None cuando no aplica (no es efectivo, o todavía no se captura
        cuánto entregó el cliente); nunca negativo -eso ya lo bloquea
        VentaCreateView.form_valid(), que exige efectivo_recibido >= total-."""
        if self.efectivo_recibido is None:
            return None
        return (self.efectivo_recibido - self.total).quantize(Decimal("0.01"))

    @property
    def importe_sin_impuesto(self):
        """Suma del desglose informativo de cada línea (ver
        VentaDetalle.importe_sin_impuesto) para el ticket de venta -no
        cambia `total`, que sigue siendo el precio final tal cual se
        cobró."""
        return sum((detalle.importe_sin_impuesto for detalle in self.detalles.all()), Decimal("0.00"))

    @property
    def importe_iva(self):
        return sum((detalle.importe_iva for detalle in self.detalles.all()), Decimal("0.00"))

    @property
    def importe_ieps(self):
        return sum((detalle.importe_ieps for detalle in self.detalles.all()), Decimal("0.00"))

    @property
    def peso_total(self):
        return sum(
            ((detalle.producto.peso or Decimal("0")) * detalle.cantidad for detalle in self.detalles.all()),
            Decimal("0.00"),
        )

    @property
    def volumen_total(self):
        return sum(
            ((detalle.producto.volumen or Decimal("0")) * detalle.cantidad for detalle in self.detalles.all()),
            Decimal("0.00"),
        )

    def clean(self):
        super().clean()
        if self.almacen_id and self.almacen.tipo != self.almacen.Tipo.SUCURSAL:
            raise ValidationError({"almacen": "Las ventas se registran desde una sucursal, no desde el CEDIS."})
        if self.efectivo_recibido is not None and (
            self.forma_pago_id is None or self.forma_pago.clave != self.CLAVE_EFECTIVO
        ):
            raise ValidationError(
                {"efectivo_recibido": "Solo se captura cuando la forma de pago es Efectivo."}
            )


class VentaPago(BaseAbstractModel):
    """Una línea del desglose cuando el cobro de una venta se dividió en
    varias formas de pago (ej. parte en efectivo, parte con tarjeta, parte
    por transferencia). Solo existen filas aquí cuando Venta.forma_pago
    quedó vacío (ver Venta.pago_dividido); la suma de `monto` de todas las
    líneas de una venta debe ser exactamente igual a Venta.total -se
    valida al guardar en VentaCreateView, no aquí, porque el total real
    solo se conoce hasta que los detalles ya están guardados con su precio
    resuelto-."""

    venta = models.ForeignKey(
        Venta,
        on_delete=models.CASCADE,
        related_name="pagos",
        verbose_name="Venta",
    )
    forma_pago = models.ForeignKey(
        "fiscal.FormaPago",
        on_delete=models.PROTECT,
        related_name="pagos_venta",
        verbose_name="Forma de pago",
    )
    monto = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Monto")
    referencia = models.CharField(max_length=50, blank=True, verbose_name="Referencia de pago")
    recibido = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Efectivo recibido",
        help_text="Solo cuando forma_pago es Efectivo; de aquí sale VentaPago.cambio.",
    )

    class Meta:
        verbose_name = "Pago de venta"
        verbose_name_plural = "Pagos de venta"
        constraints = [
            models.CheckConstraint(condition=models.Q(monto__gt=0), name="vtp_monto_positivo"),
        ]
        indexes = [
            models.Index(fields=["venta"]),
        ]

    def __str__(self):
        return f"{self.forma_pago.descripcion}: ${self.monto}"

    def get_folio_prefix(self):
        return "VTP"

    def get_slug_source(self):
        return f"{self.venta_id}-{self.forma_pago_id}-{self.uuid}"

    @property
    def display_name(self):
        return self.__str__()

    @property
    def cambio(self):
        if self.recibido is None:
            return None
        return (self.recibido - self.monto).quantize(Decimal("0.01"))

    def clean(self):
        super().clean()
        if self.recibido is not None:
            if self.forma_pago_id is None or self.forma_pago.clave != Venta.CLAVE_EFECTIVO:
                raise ValidationError(
                    {"recibido": "Solo se captura cuando la forma de pago es Efectivo."}
                )
            if self.monto is not None and self.recibido < self.monto:
                raise ValidationError({"recibido": "Lo recibido no puede ser menor que el monto asignado."})


class VentaDetalle(BaseAbstractModel):
    class Estrategia(models.TextChoices):
        FIFO = "fifo", "FIFO (primero en entrar, primero en salir)"
        FEFO = "fefo", "FEFO (primero en caducar, primero en salir)"

    venta = models.ForeignKey(
        Venta,
        on_delete=models.CASCADE,
        related_name="detalles",
        verbose_name="Venta",
    )
    producto = models.ForeignKey(
        "products.Producto",
        on_delete=models.PROTECT,
        related_name="detalles_venta",
        verbose_name="Producto",
    )
    cantidad = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Cantidad")
    precio_unitario = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Precio unitario")
    descuento = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"), verbose_name="Descuento (%)")
    lista_precio = models.ForeignKey(
        "products.ListaPrecio",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Lista de precio",
        help_text="De qué lista salió el precio_unitario capturado -no se usa para calcularlo, solo se registra para reportes como la comisión por colaborador.",
    )
    estrategia_salida = models.CharField(
        max_length=10,
        choices=Estrategia.choices,
        default=Estrategia.FIFO,
        verbose_name="Estrategia de salida",
    )
    costo_unitario = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        null=True,
        blank=True,
        editable=False,
        verbose_name="Costo unitario histórico",
        help_text="Solo en ventas importadas del sistema anterior, que no tienen lotes (ver "
        "Venta.id_legado): el costo con el que salió la mercancía ese día. Las ventas registradas "
        "aquí lo toman de sus lotes (VentaDetalleLote).",
    )
    precio_especial = models.BooleanField(
        default=False,
        editable=False,
        verbose_name="Precio especial de sucursal",
        help_text="Se cobró con un precio especial de sucursal (en scv_web, Precio 6 a 9). En las comisiones "
        "por colaborador solo cuenta para las reglas que lo incluyen (ver "
        "ComisionColaboradorLinea.comisiona_precio_especial), como en el Excel de comisiones. Hoy solo lo "
        "traen las ventas importadas del sistema anterior.",
    )

    class Meta:
        verbose_name = "Detalle de venta"
        verbose_name_plural = "Detalles de venta"
        constraints = [
            models.CheckConstraint(condition=models.Q(cantidad__gt=0), name="vtd_cantidad_positiva"),
            models.CheckConstraint(condition=models.Q(precio_unitario__gte=0), name="vtd_precio_unitario_no_negativo"),
            models.CheckConstraint(
                condition=models.Q(descuento__gte=0) & models.Q(descuento__lte=100),
                name="vtd_descuento_rango_valido",
            ),
        ]
        indexes = [
            models.Index(fields=["venta"]),
            models.Index(fields=["producto"]),
        ]

    def __str__(self):
        return f"{self.producto.nombre} x{self.cantidad}"

    def get_folio_prefix(self):
        return "VTD"

    def get_slug_source(self):
        return f"{self.venta_id}-{self.producto_id}-{self.uuid}"

    @property
    def display_name(self):
        return self.__str__()

    @property
    def subtotal(self):
        return subtotal_de_linea(self.cantidad, self.precio_unitario, self.descuento)

    @property
    def _tasas(self):
        p = self.producto
        return tasas_de_producto(p.tipo_iva, p.tasa_iva, p.aplica_ieps, p.tasa_ieps)

    @property
    def _tasa_iva(self):
        return self._tasas[0]

    @property
    def _tasa_ieps(self):
        return self._tasas[1]

    @property
    def importe_sin_impuesto(self):
        """Desglosa `subtotal` (precio final con impuestos, ya con el
        descuento de la línea aplicado) en su base sin IVA/IEPS -misma
        fórmula que products.PrecioProducto.precio_sin_impuesto, usando la
        tasa vigente del producto-. Es solo el desglose informativo que se
        imprime en el ticket; el cobro real sigue siendo `subtotal`."""
        iva, ieps = self._tasas
        return importe_sin_impuesto_de_linea(self.subtotal, iva, ieps)

    @property
    def importe_ieps(self):
        return (self.importe_sin_impuesto * self._tasa_ieps).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def importe_iva(self):
        # Por resta (no por la tasa directa) para que
        # base + IEPS + IVA sume exactamente `subtotal` en el ticket, sin
        # descuadres de centavo por redondeos encadenados.
        return self.subtotal - self.importe_sin_impuesto - self.importe_ieps

    @property
    def cantidad_devuelta(self):
        return sum(
            (d.cantidad for d in self.devoluciones.all()),
            Decimal("0.00"),
        )

    def clean(self):
        super().clean()
        if self.cantidad is not None and self.cantidad <= 0:
            raise ValidationError({"cantidad": "La cantidad debe ser mayor a cero."})
        if self.precio_unitario is not None and self.precio_unitario < 0:
            raise ValidationError({"precio_unitario": "El precio unitario no puede ser negativo."})
        if self.descuento is not None and (self.descuento < 0 or self.descuento > 100):
            raise ValidationError({"descuento": "El descuento debe estar entre 0 y 100."})


class VentaDetalleLote(BaseAbstractModel):
    """Registra de qué lote(s) salió cada línea de venta (vía FIFO/FEFO), con
    el costo de ese momento. Es lo que permite calcular un costo justo al
    reingresar mercancía por una devolución."""

    detalle = models.ForeignKey(
        VentaDetalle,
        on_delete=models.CASCADE,
        related_name="lotes",
        verbose_name="Detalle de venta",
    )
    lote = models.ForeignKey(
        "inventario.Lote",
        on_delete=models.PROTECT,
        related_name="ventas",
        verbose_name="Lote de origen",
    )
    cantidad = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Cantidad tomada")
    costo_unitario = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Costo unitario al momento de la venta")

    class Meta:
        verbose_name = "Lote de venta"
        verbose_name_plural = "Lotes de venta"
        constraints = [
            models.CheckConstraint(condition=models.Q(cantidad__gt=0), name="vtl_cantidad_positiva"),
        ]
        indexes = [
            models.Index(fields=["detalle"]),
            models.Index(fields=["lote"]),
        ]

    def __str__(self):
        return f"{self.lote} → {self.cantidad}"

    def get_folio_prefix(self):
        return "VTL"

    def get_slug_source(self):
        return f"{self.detalle_id}-{self.lote_id}-{self.uuid}"

    @property
    def display_name(self):
        return self.__str__()


class DevolucionCliente(BaseAbstractModel):
    venta = models.ForeignKey(
        Venta,
        on_delete=models.PROTECT,
        related_name="devoluciones",
        verbose_name="Venta original",
    )
    fecha = models.DateField(verbose_name="Fecha de devolución")
    motivo = models.TextField(blank=True, verbose_name="Motivo")
    id_legado = models.PositiveIntegerField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Clave en el sistema anterior",
        help_text="documento.id (NOTA_DEVOLUCION) de scv_web cuando la devolución es histórica; "
        "no reingresó nada a inventario.",
    )

    class Meta:
        verbose_name = "Devolución de cliente"
        verbose_name_plural = "Devoluciones de cliente"
        ordering = ["-fecha", "-created_at"]
        indexes = [
            models.Index(fields=["venta"]),
        ]

    def __str__(self):
        return f"{self.folio} · devolución de {self.venta.folio}"

    def get_folio_prefix(self):
        return "DEV"

    _SERIE_EN_FOLIO = re.compile(r"^(\d{2})(\d{2})[VR]\d+$")

    def _punto_venta_de_la_venta(self):
        """La caja que emitió la venta original: la de su turno o, si es una
        venta importada sin turno, la que indica la serie de su folio
        (0101V... -> sucursal 01, caja 01)."""
        from apps.products.models import PuntoVenta

        if self.venta.turno_id:
            return self.venta.turno.punto_venta_id
        coincide = self._SERIE_EN_FOLIO.match(self.venta.folio)
        if not coincide:
            return None
        return (
            PuntoVenta.objects.filter(almacen__codigo_folio=coincide.group(1), numero=int(coincide.group(2)))
            .values_list("pk", flat=True)
            .first()
        )

    def save(self, *args, **kwargs):
        # Folio con la serie de la caja que emitió la venta + D +
        # consecutivo, como en el sistema anterior (ver Venta.save).
        if self.pk is None and not self.folio and self.venta_id:
            from apps.products.models import PuntoVenta

            punto_venta_id = self._punto_venta_de_la_venta()
            if punto_venta_id:
                with transaction.atomic():
                    punto_venta = (
                        PuntoVenta.objects.select_for_update().select_related("almacen").get(pk=punto_venta_id)
                    )
                    if punto_venta.serie:
                        self.folio = punto_venta.tomar_siguiente_folio(
                            "devolucion", existe=lambda f: DevolucionCliente.objects.filter(folio=f).exists()
                        )
        super().save(*args, **kwargs)

    def get_slug_source(self):
        return f"{self.folio}-{self.venta_id}"

    @property
    def display_name(self):
        return self.__str__()


class DevolucionClienteDetalle(BaseAbstractModel):
    devolucion = models.ForeignKey(
        DevolucionCliente,
        on_delete=models.CASCADE,
        related_name="detalles",
        verbose_name="Devolución",
    )
    venta_detalle = models.ForeignKey(
        VentaDetalle,
        on_delete=models.PROTECT,
        related_name="devoluciones",
        verbose_name="Línea de venta original",
    )
    cantidad = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Cantidad devuelta")
    reingresa_a_inventario = models.BooleanField(
        default=True,
        verbose_name="Reingresa a inventario",
        help_text="Si no aplica, el producto se da de baja como merma en lugar de regresar a stock.",
    )

    class Meta:
        verbose_name = "Detalle de devolución"
        verbose_name_plural = "Detalles de devolución"
        constraints = [
            models.CheckConstraint(condition=models.Q(cantidad__gt=0), name="dvd_cantidad_positiva"),
        ]
        indexes = [
            models.Index(fields=["devolucion"]),
            models.Index(fields=["venta_detalle"]),
        ]

    def __str__(self):
        return f"{self.venta_detalle.producto.nombre} x{self.cantidad}"

    def get_folio_prefix(self):
        return "DVD"

    def get_slug_source(self):
        return f"{self.devolucion_id}-{self.venta_detalle_id}-{self.uuid}"

    @property
    def display_name(self):
        return self.__str__()

    def clean(self):
        super().clean()
        if self.cantidad is not None and self.cantidad <= 0:
            raise ValidationError({"cantidad": "La cantidad devuelta debe ser mayor a cero."})
        if self.venta_detalle_id and self.cantidad is not None:
            ya_devuelto = self.venta_detalle.cantidad_devuelta
            if self.pk:
                ya_devuelto -= type(self).objects.get(pk=self.pk).cantidad
            pendiente = self.venta_detalle.cantidad - ya_devuelto
            if self.cantidad > pendiente:
                raise ValidationError({
                    "cantidad": f"No puede devolver más de lo pendiente para esta línea ({pendiente}).",
                })


class RetiroEfectivo(BaseAbstractModel):
    """Salida de efectivo de la caja durante un turno, igual que la
    "RETIRO DE CAJA" de scvweb: por un gasto pagado con el dinero de la
    caja o por mandar efectivo a la caja fuerte. Es independiente de
    gastos.Gasto -no crea uno, solo saca el dinero con su descripción- y
    tampoco lleva saldo de caja fuerte: solo se registra la salida. Se
    resta del efectivo esperado en el corte (ver
    ventas.services.resumen_turno)."""

    class Tipo(models.TextChoices):
        GASTO = "gasto", "Gasto"
        CAJA_FUERTE = "caja_fuerte", "Envío a caja fuerte"

    turno = models.ForeignKey(
        "products.Turno",
        on_delete=models.PROTECT,
        related_name="retiros",
        verbose_name="Turno",
        help_text="El turno propio y abierto del cajero que retira (ver products.services.turno_abierto_de).",
    )
    tipo = models.CharField(max_length=20, choices=Tipo.choices, verbose_name="Tipo de retiro")
    monto = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Monto")
    descripcion = models.CharField(max_length=200, verbose_name="Descripción")
    entregado_a = models.CharField(
        max_length=120,
        blank=True,
        verbose_name="Entregado a",
        help_text="Quién recibe el efectivo (ej. el encargado que lo lleva a la caja fuerte).",
    )
    fecha = models.DateTimeField(default=timezone.now, verbose_name="Fecha")
    veces_impreso = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name="Veces impreso",
        help_text="Se incrementa cada vez que se abre el comprobante para imprimirlo o reimprimirlo.",
    )

    class Meta:
        verbose_name = "Retiro de efectivo"
        verbose_name_plural = "Retiros de efectivo"
        ordering = ["-fecha"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(monto__gt=0),
                name="ret_monto_positivo",
                violation_error_message="El monto del retiro debe ser mayor a cero.",
            ),
        ]
        indexes = [
            models.Index(fields=["turno"]),
            models.Index(fields=["fecha"]),
        ]

    def __str__(self):
        return f"{self.folio} · {self.get_tipo_display()} · ${self.monto}"

    def get_folio_prefix(self):
        return "RET"

    def get_slug_source(self):
        return f"{self.folio}-{self.turno_id}"

    @property
    def display_name(self):
        return self.__str__()

    def clean(self):
        super().clean()
        # Solo al registrarlo: un retiro ya guardado no se invalida porque
        # después se cierre el turno.
        if self.pk is None and self.turno_id:
            if not self.turno.esta_abierto:
                raise ValidationError("El turno ya está cerrado: no se puede retirar efectivo de él.")
            if not self.turno.es_de_cobro:
                raise ValidationError("Solo se puede retirar efectivo de un turno de caja (cobro).")

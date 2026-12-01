from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from apps.core.archivos import RutaAleatoria
from apps.core.models import BaseAbstractModel


class Banco(BaseAbstractModel):
    nombre = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Nombre del banco",
        error_messages={"unique": "Ya existe un %(model_name)s con este nombre."},
    )

    class Meta:
        verbose_name = "Banco"
        verbose_name_plural = "Bancos"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def get_folio_prefix(self):
        return "BAN"

    def get_slug_source(self):
        return self.nombre

    @property
    def display_name(self):
        return self.nombre.strip()


class CuentaPorPagar(BaseAbstractModel):
    class Estatus(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        PARCIAL = "parcial", "Pago parcial"
        PAGADA = "pagada", "Pagada"
        CANCELADA = "cancelada", "Cancelada"

    orden_compra = models.OneToOneField(
        "compras.OrdenCompra",
        on_delete=models.PROTECT,
        related_name="cuenta_por_pagar",
        verbose_name="Orden de compra",
    )
    monto_total = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Monto total")
    fecha_emision = models.DateField(verbose_name="Fecha de emisión")
    fecha_vencimiento = models.DateField(verbose_name="Fecha de vencimiento")
    fecha_limite_pronto_pago = models.DateField(
        null=True, blank=True, verbose_name="Fecha límite para pronto pago"
    )
    estatus = models.CharField(
        max_length=10,
        choices=Estatus.choices,
        default=Estatus.PENDIENTE,
        verbose_name="Estatus",
    )
    observaciones = models.TextField(blank=True, verbose_name="Observaciones")
    id_legado = models.PositiveIntegerField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Clave en el sistema anterior",
        help_text="adeudo.id de scv_web cuando la cuenta es de una compra histórica (ver "
        "pagos.management.commands.import_legacy_cuentas_por_pagar); vacío en las generadas aquí.",
    )

    class Meta:
        verbose_name = "Cuenta por pagar"
        verbose_name_plural = "Cuentas por pagar"
        ordering = ["fecha_vencimiento"]
        constraints = [
            models.CheckConstraint(condition=models.Q(monto_total__gt=0), name="cxp_monto_total_positivo"),
        ]
        indexes = [
            models.Index(fields=["estatus"]),
            models.Index(fields=["fecha_vencimiento"]),
        ]

    def __str__(self):
        return f"{self.folio} · {self.orden_compra.proveedor.display_name}"

    def get_folio_prefix(self):
        return "CXP"

    def get_slug_source(self):
        return f"{self.folio}-{self.orden_compra_id}"

    @property
    def display_name(self):
        return self.__str__()

    @property
    def proveedor(self):
        return self.orden_compra.proveedor

    @property
    def total_pagado(self):
        # Un pago Inactivo (is_active=False) todavía no liquida realmente
        # el adeudo -típicamente porque es por compensación/nota de crédito
        # y ese documento aún no existe, ver Pago.clean()- así que no
        # cuenta aquí hasta que se marque Activo.
        return sum((p.monto_pagado for p in self.pagos.all() if p.is_active), Decimal("0.00"))

    @property
    def total_descuento(self):
        return sum((p.monto_descuento for p in self.pagos.all() if p.is_active), Decimal("0.00"))

    @property
    def saldo_pendiente(self):
        return self.monto_total - self.total_pagado - self.total_descuento

    @property
    def esta_vencida(self):
        from django.utils import timezone
        return (
            self.estatus in (self.Estatus.PENDIENTE, self.Estatus.PARCIAL)
            and self.fecha_vencimiento < timezone.localdate()
        )

    def actualizar_estatus(self):
        if self.estatus == self.Estatus.CANCELADA:
            return
        saldo = self.saldo_pendiente
        if saldo <= 0:
            self.estatus = self.Estatus.PAGADA
        elif self.total_pagado > 0 or self.total_descuento > 0:
            self.estatus = self.Estatus.PARCIAL
        else:
            self.estatus = self.Estatus.PENDIENTE
        self.save(update_fields=["estatus", "updated_at", "updated_by"])

    def clean(self):
        super().clean()
        if self.orden_compra_id and self.orden_compra.estatus not in (
            self.orden_compra.Estatus.PARCIAL,
            self.orden_compra.Estatus.RECIBIDA,
        ):
            raise ValidationError({
                "orden_compra": "Solo se puede generar una cuenta por pagar de una orden ya recibida (parcial o completa).",
            })
        if self.monto_total is not None and self.monto_total <= 0:
            raise ValidationError({"monto_total": "El monto total debe ser mayor a cero."})
        if (
            self.fecha_vencimiento
            and self.fecha_emision
            and self.fecha_vencimiento < self.fecha_emision
        ):
            raise ValidationError({"fecha_vencimiento": "La fecha de vencimiento no puede ser anterior a la de emisión."})


class ReciboPago(BaseAbstractModel):
    """Un evento de pago: agrupa uno o varios `Pago` (a una o varias cuentas
    del mismo proveedor) liquidados juntos, con su propio número
    consecutivo (1, 2, 3...) -distinto del folio interno aleatorio que usa
    el resto del sistema- porque así se lleva el control administrativo de
    pagos en papel. Se crea siempre desde las vistas de registrar pago,
    nunca directo: por eso no repite aquí el comprobante (ya vive en cada
    Pago, que además es el mismo archivo para todos los de un mismo
    evento)."""

    numero = models.PositiveIntegerField(unique=True, editable=False, verbose_name="Número")
    proveedor = models.ForeignKey(
        "proveedores.Proveedor",
        on_delete=models.PROTECT,
        related_name="recibos_pago",
        verbose_name="Proveedor",
    )
    fecha_pago = models.DateField(verbose_name="Fecha de pago")
    forma_pago = models.ForeignKey(
        "fiscal.FormaPago",
        on_delete=models.PROTECT,
        related_name="recibos_pago",
        verbose_name="Forma de pago",
    )
    banco = models.ForeignKey(
        Banco,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="recibos_pago",
        verbose_name="Banco",
    )
    numero_referencia = models.CharField(
        max_length=50, blank=True, verbose_name="Número de cheque o nota de crédito"
    )
    observaciones = models.TextField(blank=True, verbose_name="Observaciones")
    id_legado = models.PositiveIntegerField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Clave en el sistema anterior",
        help_text="pago.id de scv_web cuando el recibo es un pago histórico; vacío en los registrados aquí.",
    )

    class Meta:
        verbose_name = "Recibo de pago"
        verbose_name_plural = "Recibos de pago"
        ordering = ["-numero"]
        indexes = [
            models.Index(fields=["proveedor"]),
            models.Index(fields=["fecha_pago"]),
        ]

    def __str__(self):
        return f"Recibo {self.numero} · {self.proveedor.display_name}"

    def get_folio_prefix(self):
        return "REC"

    def get_slug_source(self):
        return f"{self.numero}-{self.proveedor_id}"

    @property
    def display_name(self):
        return self.__str__()

    @property
    def importe_total(self):
        return sum((p.monto_pagado for p in self.pagos.all()), Decimal("0.00"))

    @property
    def esta_activo(self):
        """True si todos sus pagos siguen activos -nada pendiente de nota
        de crédito-, para el filtro de "lo realmente ya pagado"."""
        pagos = list(self.pagos.all())
        return bool(pagos) and all(p.is_active for p in pagos)

    def _guardar_con_numero_nuevo(self, *args, **kwargs):
        with transaction.atomic():
            ultimo = ReciboPago.objects.select_for_update().order_by("-numero").first()
            self.numero = (ultimo.numero if ultimo else 0) + 1
            super().save(*args, **kwargs)

    def save(self, *args, **kwargs):
        if self.numero is not None:
            super().save(*args, **kwargs)
            return
        # Igual que BaseAbstractModel con folio/slug: se reintenta si dos
        # recibos se crean en paralelo y calculan el mismo "siguiente"
        # número antes de que el primero se confirme. El except queda
        # FUERA del "with" de cada intento para que Django ya haya hecho
        # el rollback al savepoint antes de reintentar.
        for _ in range(3):
            try:
                self._guardar_con_numero_nuevo(*args, **kwargs)
                return
            except IntegrityError:
                self.numero = None
        self._guardar_con_numero_nuevo(*args, **kwargs)


class Pago(BaseAbstractModel):
    # Claves del catálogo oficial SAT c_FormaPago (fiscal.FormaPago) que
    # requieren o admiten un dato adicional al registrar el pago.
    CLAVE_TRANSFERENCIA = "03"
    CLAVE_CHEQUE = "02"
    CLAVE_COMPENSACION = "17"  # "Nota de crédito" del proveedor en la operación del negocio.
    CLAVE_TARJETA_CREDITO = "04"
    CLAVE_TARJETA_DEBITO = "28"
    # El banco es obligatorio en transferencia y opcional (para reconciliar
    # el estado de cuenta) en pago con tarjeta o cheque.
    CLAVES_CON_BANCO = (CLAVE_TRANSFERENCIA, CLAVE_CHEQUE, CLAVE_TARJETA_CREDITO, CLAVE_TARJETA_DEBITO)

    cuenta_por_pagar = models.ForeignKey(
        CuentaPorPagar,
        on_delete=models.CASCADE,
        related_name="pagos",
        verbose_name="Cuenta por pagar",
    )
    recibo = models.ForeignKey(
        ReciboPago,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos",
        verbose_name="Recibo de pago",
        help_text="Agrupa este pago con los demás del mismo evento (ej. varias cuentas pagadas juntas).",
    )
    fecha_pago = models.DateField(verbose_name="Fecha de pago")
    monto_pagado = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Monto pagado")
    forma_pago = models.ForeignKey(
        "fiscal.FormaPago",
        on_delete=models.PROTECT,
        related_name="pagos_proveedor",
        verbose_name="Forma de pago",
    )
    banco = models.ForeignKey(
        Banco,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos",
        verbose_name="Banco",
        help_text="Requerido para transferencia; opcional para pago con cheque, tarjeta de crédito o débito.",
    )
    numero_referencia = models.CharField(
        max_length=50,
        blank=True,
        verbose_name="Número de cheque o nota de crédito",
        help_text="Requerido cuando la forma de pago es cheque nominativo o compensación (nota de crédito).",
    )
    comprobante = models.FileField(
        upload_to=RutaAleatoria("pagos/comprobantes"),
        null=True,
        blank=True,
        verbose_name="Comprobante de pago",
    )
    aplica_descuento_pronto_pago = models.BooleanField(
        default=False, verbose_name="Aplica descuento por pronto pago"
    )
    monto_descuento = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), verbose_name="Monto de descuento"
    )
    observaciones = models.TextField(blank=True, verbose_name="Observaciones")
    id_legado = models.PositiveIntegerField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Clave en el sistema anterior",
        help_text="pago_detalles.id de scv_web (lo que un pago aplicó a una compra) cuando el pago es "
        "histórico; vacío en los registrados aquí.",
    )

    class Meta:
        verbose_name = "Pago a proveedor"
        verbose_name_plural = "Pagos a proveedores"
        ordering = ["-fecha_pago", "-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(monto_pagado__gt=0), name="pago_monto_pagado_positivo"),
            models.CheckConstraint(condition=models.Q(monto_descuento__gte=0), name="pago_monto_descuento_no_negativo"),
        ]
        indexes = [
            models.Index(fields=["cuenta_por_pagar"]),
            models.Index(fields=["fecha_pago"]),
        ]

    def __str__(self):
        return f"{self.folio} · ${self.monto_pagado} a {self.cuenta_por_pagar.proveedor.display_name}"

    def get_folio_prefix(self):
        return "PAG"

    def get_slug_source(self):
        return f"{self.folio}-{self.cuenta_por_pagar_id}"

    @property
    def display_name(self):
        return self.__str__()

    def clean(self):
        super().clean()
        if self.monto_pagado is not None and self.monto_pagado <= 0:
            raise ValidationError({"monto_pagado": "El monto pagado debe ser mayor a cero."})

        if self.forma_pago_id:
            clave = self.forma_pago.clave
            if not self.pk and clave == self.CLAVE_COMPENSACION:
                # Un pago por compensación (nota de crédito) se registra
                # Inactivo por default: el adeudo no queda realmente
                # liquidado hasta que exista el documento de la nota de
                # crédito. El usuario lo marca Activo cuando ya se elaboró
                # (ver Pago.is_active / CuentaPorPagar.total_pagado, que
                # solo cuenta los pagos activos). Los demás medios de pago
                # mueven el dinero de inmediato, así que nacen Activos
                # (default de BaseAbstractModel).
                self.is_active = False
            if clave == self.CLAVE_TRANSFERENCIA and not self.banco_id:
                raise ValidationError({"banco": "Indica el banco de la transferencia."})
            if clave not in self.CLAVES_CON_BANCO and self.banco_id:
                raise ValidationError({
                    "banco": "El banco solo aplica cuando la forma de pago es transferencia, cheque o pago con tarjeta.",
                })
            if clave in (self.CLAVE_CHEQUE, self.CLAVE_COMPENSACION) and not self.numero_referencia:
                etiqueta = "cheque" if clave == self.CLAVE_CHEQUE else "nota de crédito"
                raise ValidationError({"numero_referencia": f"Indica el número de {etiqueta}."})
            if clave not in (self.CLAVE_CHEQUE, self.CLAVE_COMPENSACION) and self.numero_referencia:
                raise ValidationError({
                    "numero_referencia": "Este número solo aplica para cheque nominativo o compensación (nota de crédito).",
                })

        if not self.cuenta_por_pagar_id:
            return

        cuenta = self.cuenta_por_pagar
        # "saldo_antes" es el saldo pendiente como si ESTE pago no existiera
        # todavía: se le sobrepone (suma de vuelta) lo que este mismo pago
        # ya venía descontando -pero solo si venía activo-, porque
        # cuenta.saldo_pendiente ya excluye a los pagos Inactivos (ver
        # CuentaPorPagar.total_pagado). Sin ese cuidado, reactivar un pago
        # que estaba Inactivo (editar_pago_view) sumaría su propio monto
        # dos veces al saldo disponible y dejaría pasar un monto que en
        # realidad ya no cabe.
        contribucion_previa = Decimal("0.00")
        if self.pk:
            pago_previo = Pago.objects.get(pk=self.pk)
            if pago_previo.is_active:
                contribucion_previa = pago_previo.monto_pagado + pago_previo.monto_descuento
        saldo_antes = cuenta.saldo_pendiente + contribucion_previa

        self.monto_descuento = Decimal("0.00")
        if self.aplica_descuento_pronto_pago:
            proveedor = cuenta.proveedor
            if not cuenta.fecha_limite_pronto_pago:
                raise ValidationError({
                    "aplica_descuento_pronto_pago": "Esta cuenta no tiene condición de pronto pago.",
                })
            if self.fecha_pago and self.fecha_pago > cuenta.fecha_limite_pronto_pago:
                raise ValidationError({
                    "aplica_descuento_pronto_pago": f"El plazo de pronto pago venció el {cuenta.fecha_limite_pronto_pago}.",
                })
            ya_aplicado = cuenta.pagos.filter(aplica_descuento_pronto_pago=True).exclude(pk=self.pk).exists()
            if ya_aplicado:
                raise ValidationError({
                    "aplica_descuento_pronto_pago": "Esta cuenta ya tiene un pago con descuento por pronto pago aplicado.",
                })
            self.monto_descuento = (cuenta.monto_total * proveedor.descuento_pronto_pago / Decimal("100")).quantize(
                Decimal("0.01")
            )

        # Un pago que se guarda/queda Inactivo no cuenta en el saldo (ver
        # CuentaPorPagar.total_pagado), así que su monto no tiene por qué
        # caber en él -el límite solo aplica al pago que sí va a contar-.
        if self.is_active and self.monto_pagado + self.monto_descuento > saldo_antes:
            raise ValidationError({
                "monto_pagado": f"El monto excede el saldo pendiente (${saldo_antes}).",
            })

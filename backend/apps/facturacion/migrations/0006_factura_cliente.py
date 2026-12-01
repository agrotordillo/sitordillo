import django.db.models.deletion
from django.db import migrations, models


def receptor_desde_venta(apps, schema_editor):
    # Hasta ahora el receptor siempre era el cliente de la venta.
    Factura = apps.get_model("facturacion", "Factura")
    for factura in Factura.objects.select_related("venta").only("id", "venta__cliente_id"):
        Factura.objects.filter(pk=factura.pk).update(cliente_id=factura.venta.cliente_id)


class Migration(migrations.Migration):

    dependencies = [
        ("clientes", "0005_cliente_direccion"),
        ("facturacion", "0005_timbrado_seguro"),
    ]

    operations = [
        migrations.AddField(
            model_name="factura",
            name="cliente",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="facturas",
                to="clientes.cliente",
                verbose_name="Cliente (receptor)",
            ),
        ),
        migrations.RunPython(receptor_desde_venta, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="factura",
            name="cliente",
            field=models.ForeignKey(
                help_text="A quién se factura. Normalmente el cliente de la venta, pero una venta a "
                "Público en general se factura al cliente que regresa a pedirla después, sin cambiar "
                "la venta (sus precios, comisiones y reportes siguen como se cobró).",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="facturas",
                to="clientes.cliente",
                verbose_name="Cliente (receptor)",
            ),
        ),
    ]

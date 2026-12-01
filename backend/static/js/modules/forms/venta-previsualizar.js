// Vista previa de la venta antes de registrarla (venta_form.html): al
// enviar el formulario con data-previsualizar-venta se abre el diálogo
// #dialogo-previsualizar-venta con el cliente, los productos, el total y
// la forma de cobro tal como están capturados; solo "Confirmar y
// registrar" lo envía de verdad. "Corregir" cierra el diálogo y deja todo
// como estaba.
//
// En fase de captura, igual que data-confirmar (ver acciones.js): corre
// antes que envio-unico.js, así un envío que no se confirma no deshabilita
// los botones ni consume el token de envío.
(() => {
  const formatoMoneda = (valor) =>
    "$" + (valor || 0).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const numero = (texto) => parseFloat(String(texto || "").replace(/[^0-9.-]/g, "")) || 0;
  const visible = (fila) => fila.dataset.removed !== "true" && fila.style.display !== "none";

  function celda(texto, clase) {
    const td = document.createElement("td");
    td.className = clase || "px-3 py-2";
    td.textContent = texto;
    return td;
  }

  function lineasProductos(form) {
    const lineas = [];
    form.querySelectorAll("tr.formset-row").forEach((fila) => {
      const cantidadEl = fila.querySelector(".fs-cantidad");
      const productoEl = fila.querySelector('input[name$="-producto"]');
      if (!cantidadEl || !productoEl || !visible(fila) || !productoEl.value) return;
      const cantidad = numero(cantidadEl.value);
      const precio = numero(fila.querySelector(".fs-precio")?.value);
      lineas.push({
        producto: fila.querySelector(".producto-search-input")?.value || "(producto)",
        cantidad,
        precio,
        importe: cantidad * precio,
      });
    });
    return lineas;
  }

  function formasDeCobro(form) {
    const dividido = form.querySelector("#id_pago_dividido")?.checked;
    if (!dividido) {
      const select = form.querySelector("#id_forma_pago");
      const opcion = select?.selectedOptions[0];
      const forma = { descripcion: opcion && opcion.value ? opcion.textContent.trim() : "(sin forma de pago)" };
      const recibido = form.querySelector("#id_efectivo_recibido");
      if (opcion?.dataset.clave === "01" && recibido?.value) {
        forma.detalle = `Recibido ${formatoMoneda(numero(recibido.value))} · Cambio ${
          form.querySelector("#venta-cambio-simple")?.textContent || "$0.00"
        }`;
      }
      return [forma];
    }
    const formas = [];
    form.querySelectorAll('select[name^="pagos-"][name$="-forma_pago"]').forEach((select) => {
      const fila = select.closest("tr");
      const monto = fila?.querySelector('input[name$="-monto"]');
      if (!fila || !visible(fila) || !select.value || !monto?.value) return;
      formas.push({
        descripcion: select.selectedOptions[0].textContent.trim(),
        monto: numero(monto.value),
      });
    });
    return formas;
  }

  function llenarDialogo(dialogo, form) {
    dialogo.querySelector("[data-prev-cliente]").textContent =
      form.querySelector(".cliente-search-input")?.value || "(sin cliente)";
    dialogo.querySelector("[data-prev-remision]").hidden = !form.querySelector("#id_es_remision")?.checked;

    const lineas = lineasProductos(form);
    const cuerpo = dialogo.querySelector("[data-prev-lineas]");
    cuerpo.replaceChildren();
    lineas.forEach((linea) => {
      const tr = document.createElement("tr");
      tr.append(
        celda(linea.producto, "px-3 py-2 text-gray-800"),
        celda(linea.cantidad.toLocaleString("es-MX"), "px-3 py-2 text-right"),
        celda(formatoMoneda(linea.precio), "px-3 py-2 text-right"),
        celda(formatoMoneda(linea.importe), "px-3 py-2 text-right font-medium text-gray-800"),
      );
      cuerpo.append(tr);
    });
    if (!lineas.length) {
      const tr = document.createElement("tr");
      const td = celda("No hay productos capturados.", "px-3 py-4 text-center text-gray-400");
      td.colSpan = 4;
      tr.append(td);
      cuerpo.append(tr);
    }
    dialogo.querySelector("[data-prev-articulos]").textContent =
      `${lineas.length} producto${lineas.length === 1 ? "" : "s"}`;
    dialogo.querySelector("[data-prev-total]").textContent =
      "$" + (document.getElementById("venta-total-display")?.textContent || "0.00");

    const lista = dialogo.querySelector("[data-prev-cobro]");
    lista.replaceChildren();
    formasDeCobro(form).forEach((forma) => {
      const li = document.createElement("li");
      li.textContent = forma.descripcion + (forma.monto !== undefined ? `: ${formatoMoneda(forma.monto)}` : "");
      if (forma.detalle) {
        const detalle = document.createElement("span");
        detalle.className = "block text-xs text-gray-500";
        detalle.textContent = forma.detalle;
        li.append(detalle);
      }
      lista.append(li);
    });

    dialogo.querySelector("[data-prev-confirmar]").disabled = !lineas.length;
  }

  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-previsualizar-venta")) return;
      if (form.dataset.previsualizada === "1") return;
      const dialogo = document.getElementById("dialogo-previsualizar-venta");
      if (!dialogo) return;

      event.preventDefault();
      event.stopImmediatePropagation();
      llenarDialogo(dialogo, form);
      dialogo.showModal();
    },
    true,
  );

  document.addEventListener("click", (event) => {
    const dialogo = document.getElementById("dialogo-previsualizar-venta");
    if (!dialogo || !(event.target instanceof Element)) return;

    if (event.target.closest("[data-prev-corregir]")) {
      dialogo.close();
    } else if (event.target.closest("[data-prev-confirmar]")) {
      const form = document.querySelector("form[data-previsualizar-venta]");
      if (!form) return;
      form.dataset.previsualizada = "1";
      dialogo.close();
      form.requestSubmit();
    }
  });
})();

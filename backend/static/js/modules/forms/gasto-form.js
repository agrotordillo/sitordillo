document.addEventListener("alpine:init", () => {
  // Combina en un solo componente el toggle de "gasto compartido" y el
  // formset de distribución por centro de costo, porque ambas cosas
  // dependen una de la otra: el formset solo se muestra y valida cuando el
  // checkbox está activo, y su suma se compara en vivo contra el importe
  // capturado. También muestra la guía contabilizadora del concepto elegido.
  Alpine.data("gastoForm", (config) => ({
    compartido: false,
    totalAsignado: 0,
    restante: 0,
    guia: null,
    sinRetiros: false,
    retiroInfo: null,

    init() {
      this._initRetiros();

      const guiaScript = document.querySelector(config.guiaSelector);
      const guias = guiaScript ? JSON.parse(guiaScript.textContent) : {};
      const conceptoInput = document.querySelector(config.conceptoSelector);
      const mostrarGuia = () => {
        this.guia = guias[conceptoInput?.value] || null;
      };
      conceptoInput?.addEventListener("change", mostrarGuia);
      mostrarGuia();

      this._rows = this.$refs.rows;
      this._emptyTemplate = this.$refs.emptyRow;
      this._totalFormsInput = document.querySelector(config.totalFormsSelector);
      // Para recuperar un borrador con renglones agregados (borrador-formulario.js).
      if (this._totalFormsInput) this._totalFormsInput.agregarRenglon = () => this.addRow();
      this._importeInput = document.querySelector(config.importeSelector);
      this._compartidoInput = document.querySelector(config.compartidoSelector);

      this.compartido = this._compartidoInput ? this._compartidoInput.checked : false;
      this._compartidoInput?.addEventListener("change", (event) => {
        this.compartido = event.target.checked;
      });
      this._importeInput?.addEventListener("input", () => this._recalculate());

      this._rows.querySelectorAll(".formset-row").forEach((row) => this._bindRow(row));
      this._recalculate();
    },

    // Retiro de caja: al cambiar la sucursal de salida o la fecha se piden
    // al servidor los retiros de tipo Gasto de esa sucursal en ese día que
    // aún no tienen gasto. Al elegir uno se copia su monto al importe (debe
    // ser exactamente el mismo) y, si la descripción está vacía, lo que
    // anotó la cajera.
    _initRetiros() {
      const sucursal = document.querySelector(config.sucursalSelector);
      const fecha = document.querySelector(config.fechaSelector);
      const retiro = document.querySelector(config.retiroSelector);
      const importe = document.querySelector(config.importeSelector);
      const descripcion = document.querySelector(config.descripcionSelector);
      if (!sucursal || !fecha || !retiro?.dataset.retirosUrl) return;

      // Datos de cada retiro (monto, turno, factura global...) por id.
      const datos = JSON.parse(retiro.dataset.retiros || "{}");
      const mostrarInfo = () => { this.retiroInfo = datos[retiro.value] || null; };
      mostrarInfo();
      const hayFiltro = () => Boolean(sucursal.value && fecha.value);
      const opcionesReales = () => [...retiro.options].filter((o) => o.value).length;
      this.sinRetiros = hayFiltro() && opcionesReales() === 0;

      // Al editar, el retiro que ya tenía el gasto no vuelve del servidor
      // (ya está ligado): se conserva su opción para cuando el filtro
      // regrese a su sucursal y fecha.
      const original = retiro.value ? retiro.selectedOptions[0].cloneNode(true) : null;
      const filtroOriginal = `${sucursal.value}|${fecha.value}`;

      let consulta = 0;
      const cargar = async () => {
        const esta = ++consulta;
        const elegido = retiro.value;
        let retiros = [];
        if (hayFiltro()) {
          const params = new URLSearchParams({ sucursal: sucursal.value, fecha: fecha.value });
          try {
            const res = await fetch(`${retiro.dataset.retirosUrl}?${params}`, { headers: { Accept: "application/json" } });
            if (!res.ok) return;
            retiros = (await res.json()).retiros || [];
          } catch {
            return;
          }
        }
        // Una respuesta vieja (se cambió otra vez el filtro) se ignora.
        if (esta !== consulta) return;

        retiros.forEach((r) => { datos[String(r.id)] = r; });
        const opciones = retiros.map((r) => new Option(r.texto, String(r.id)));
        if (original && `${sucursal.value}|${fecha.value}` === filtroOriginal) opciones.unshift(original.cloneNode(true));
        retiro.replaceChildren(new Option("---------", ""), ...opciones);
        retiro.value = opciones.some((o) => o.value === elegido) ? elegido : "";
        this.sinRetiros = hayFiltro() && opciones.length === 0;
        mostrarInfo();
      };

      sucursal.addEventListener("change", cargar);
      fecha.addEventListener("change", cargar);
      retiro.addEventListener("change", () => {
        mostrarInfo();
        const elegido = datos[retiro.value];
        if (!elegido) return;
        if (importe && importe.value !== elegido.monto) {
          importe.value = elegido.monto;
          importe.dispatchEvent(new Event("input", { bubbles: true }));
        }
        if (descripcion && !descripcion.value.trim() && elegido.descripcion) {
          descripcion.value = elegido.descripcion;
        }
      });
    },

    addRow() {
      const index = parseInt(this._totalFormsInput.value, 10);
      const html = this._emptyTemplate.innerHTML.replaceAll("__prefix__", index);
      const wrapper = document.createElement("tbody");
      wrapper.innerHTML = html.trim();
      const row = wrapper.firstElementChild;
      if (!row) return;

      this._rows.appendChild(row);
      this._totalFormsInput.value = index + 1;
      this._bindRow(row);
      this._recalculate();
    },

    removeRow(button) {
      const row = button.closest(".formset-row");
      if (!row) return;

      const deleteInput = row.querySelector('input[name$="-DELETE"]');
      if (deleteInput) deleteInput.checked = true;

      row.style.display = "none";
      row.dataset.removed = "true";
      this._recalculate();
    },

    _bindRow(row) {
      row.querySelectorAll(".fs-monto").forEach((el) => {
        el.addEventListener("input", () => this._recalculate());
      });
    },

    _recalculate() {
      let suma = 0;
      this._rows.querySelectorAll(".formset-row").forEach((row) => {
        if (row.dataset.removed === "true") return;
        suma += parseFloat(row.querySelector(".fs-monto")?.value) || 0;
      });
      this.totalAsignado = suma;
      this.restante = (parseFloat(this._importeInput?.value) || 0) - suma;
    },

    formatMoney(value) {
      return (value || 0).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    },
  }));
});

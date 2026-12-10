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
    sinTurnos: false,

    init() {
      this._initTurnos();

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

    // Turno de caja: al cambiar la sucursal de salida o la fecha se piden
    // al servidor los turnos de caja de esa sucursal en ese día (abiertos
    // o cerrados). Se conserva el turno elegido si sigue en la lista.
    _initTurnos() {
      const sucursal = document.querySelector(config.sucursalSelector);
      const fecha = document.querySelector(config.fechaSelector);
      const turno = document.querySelector(config.turnoSelector);
      if (!sucursal || !fecha || !turno?.dataset.turnosUrl) return;

      const hayFiltro = () => Boolean(sucursal.value && fecha.value);
      const opcionesReales = () => [...turno.options].filter((o) => o.value).length;
      this.sinTurnos = hayFiltro() && opcionesReales() === 0;

      let consulta = 0;
      const cargar = async () => {
        const esta = ++consulta;
        const elegido = turno.value;
        let turnos = [];
        if (hayFiltro()) {
          const params = new URLSearchParams({ sucursal: sucursal.value, fecha: fecha.value });
          try {
            const res = await fetch(`${turno.dataset.turnosUrl}?${params}`, { headers: { Accept: "application/json" } });
            if (!res.ok) return;
            turnos = (await res.json()).turnos || [];
          } catch {
            return;
          }
        }
        // Una respuesta vieja (se cambió otra vez el filtro) se ignora.
        if (esta !== consulta) return;

        const vacia = new Option("---------", "");
        turno.replaceChildren(vacia, ...turnos.map((t) => new Option(t.texto, String(t.id))));
        turno.value = turnos.some((t) => String(t.id) === elegido) ? elegido : "";
        this.sinTurnos = hayFiltro() && turnos.length === 0;
      };

      sucursal.addEventListener("change", cargar);
      fecha.addEventListener("change", cargar);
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

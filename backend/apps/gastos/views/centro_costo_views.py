from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Q
from django.urls import reverse_lazy
from django.views.generic import CreateView, ListView, UpdateView

from apps.gastos.forms import CentroCostoForm
from apps.gastos.models import CentroCosto


class CentroCostoListView(PermissionRequiredMixin, ListView):
    permission_required = "gastos.view_centrocosto"
    model = CentroCosto
    template_name = "gastos/centro_costo_list.html"
    context_object_name = "centros_costo"
    extra_context = {"active_module": "expenses"}

    def get_queryset(self):
        queryset = super().get_queryset().select_related("almacen")
        q = self.request.GET.get("q", "").strip()
        if q:
            queryset = queryset.filter(Q(nombre__icontains=q) | Q(codigo__icontains=q))
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["q"] = self.request.GET.get("q", "").strip()
        return context


class CentroCostoCreateView(PermissionRequiredMixin, SuccessMessageMixin, CreateView):
    permission_required = "gastos.add_centrocosto"
    model = CentroCosto
    form_class = CentroCostoForm
    template_name = "gastos/centro_costo_form.html"
    success_url = reverse_lazy("gastos:centro-costo-list")
    success_message = "Centro de costo creado correctamente."
    extra_context = {"active_module": "expenses"}

    def form_invalid(self, form):
        messages.error(self.request, "No fue posible guardar el centro de costo. Revisa los campos.")
        return super().form_invalid(form)


class CentroCostoUpdateView(PermissionRequiredMixin, SuccessMessageMixin, UpdateView):
    permission_required = "gastos.change_centrocosto"
    model = CentroCosto
    form_class = CentroCostoForm
    template_name = "gastos/centro_costo_form.html"
    success_url = reverse_lazy("gastos:centro-costo-list")
    success_message = "Centro de costo actualizado correctamente."
    extra_context = {"active_module": "expenses"}

    def form_invalid(self, form):
        messages.error(self.request, "No fue posible guardar el centro de costo. Revisa los campos.")
        return super().form_invalid(form)

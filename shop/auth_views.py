from functools import wraps
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from .forms import ProductManageForm, StudentRegistrationForm
from .models import Order, PaymentInfo, Product
from .services import CheckoutService, ShopRuleError


def owner_required(view_func):
  """Allows only authenticated staff/shop-owner users; raises 403 otherwise."""

  @login_required
  @wraps(view_func)
  def _wrapped_view(request, *args, **kwargs):
    if not request.user.is_staff:
      raise PermissionDenied('Only the shop owner can access this page.')
    return view_func(request, *args, **kwargs)

  return _wrapped_view


def register_view(request):
  if request.user.is_authenticated:
    return redirect('shop:product_list')

  if request.method == 'POST':
    form = StudentRegistrationForm(request.POST)
    if form.is_valid():
      user = form.save()
      login(request, user)
      return redirect('shop:product_list')
  else:
    form = StudentRegistrationForm()

  return render(request, 'shop/register.html', {'form': form})


class StudentLoginView(LoginView):
  template_name = 'shop/login.html'
  redirect_authenticated_user = True
  next_page = 'shop:product_list'


class StudentLogoutView(LogoutView):
  next_page = 'shop:home'


@owner_required
def manage_products(request):
  """Shop-owner dashboard to view products, add items, manage payment info, and confirm orders."""
  products = Product.objects.select_related('category').order_by('-created_at')
  pending_orders = (
      Order.objects.filter(status=Order.STATUS_PENDING_PAYMENT)
      .select_related('buyer')
      .prefetch_related('orderitem_set__product')
      .order_by('-created_at', '-id')
  )
  payment_info = PaymentInfo.get_solo()

  if request.method == 'POST':
    form = ProductManageForm(request.POST, request.FILES)
    if form.is_valid():
      product = form.save()
      messages.success(request, f'Added "{product.title}" to inventory.')
      return redirect('shop:manage_products')
  else:
    form = ProductManageForm()

  return render(
      request,
      'shop/manage_products.html',
      {
          'products': products,
          'form': form,
          'pending_orders': pending_orders,
          'payment_info': payment_info,
      },
  )


@owner_required
@require_POST
def confirm_order(request, order_id):
  """Confirms payment for a pending order and deducts product stock atomically."""
  try:
    order = CheckoutService.confirm_order(order_id)
    messages.success(
        request,
        f'Confirmed Order #{order.id} and updated product inventory.',
    )
  except ShopRuleError as exc:
    messages.error(request, str(exc))
  return redirect('shop:manage_products')


@owner_required
@require_POST
def cancel_order(request, order_id):
  """Declines/cancels a pending order without deducting stock."""
  try:
    order = CheckoutService.cancel_order(order_id)
    messages.info(request, f'Cancelled Order #{order.id}.')
  except ShopRuleError as exc:
    messages.error(request, str(exc))
  return redirect('shop:manage_products')


@owner_required
@require_POST
def update_payment_info(request):
  """Updates the shopkeeper's open status, QR image, card/account details, and payment instructions."""
  payment_info = PaymentInfo.get_solo()
  payment_info.is_open = request.POST.get('is_open') == 'on'
  payment_info.card_or_account = request.POST.get('card_or_account', '').strip()
  payment_info.instructions = request.POST.get('instructions', '').strip()
  if 'qr_image' in request.FILES:
    payment_info.qr_image = request.FILES['qr_image']
  payment_info.save()
  status_label = 'Open' if payment_info.is_open else 'Closed'
  messages.success(
      request, f'Updated shop payment details (Shop is now {status_label}).'
  )
  return redirect('shop:manage_products')


@owner_required
@require_POST
def update_product_stock(request, pk):
  """Quick inline stock update for the shop owner."""
  product = get_object_or_404(Product, pk=pk)
  raw_stock = request.POST.get('stock', '').strip()

  try:
    new_stock = int(raw_stock)
    if new_stock < 0:
      raise ValueError
  except ValueError:
    messages.error(request, 'Stock must be 0 or a positive whole number.')
    return redirect('shop:manage_products')

  product.stock = new_stock
  product.save(update_fields=['stock'])
  messages.success(
      request, f'Updated "{product.title}" stock to {product.stock}.'
  )
  return redirect('shop:manage_products')


@owner_required
def edit_product(request, pk):
  """Full edit page for updating product details, price, stock, or image."""
  product = get_object_or_404(Product, pk=pk)
  if request.method == 'POST':
    form = ProductManageForm(request.POST, request.FILES, instance=product)
    if form.is_valid():
      form.save()
      messages.success(request, f'Updated "{product.title}".')
      return redirect('shop:manage_products')
  else:
    form = ProductManageForm(instance=product)

  return render(
      request,
      'shop/edit_product.html',
      {'form': form, 'product': product},
  )


@owner_required
def delete_product(request, pk):
  product = get_object_or_404(Product, pk=pk)
  if request.method == 'POST':
    title = product.title
    product.delete()
    messages.info(request, f'Deleted "{title}".')
  return redirect('shop:manage_products')
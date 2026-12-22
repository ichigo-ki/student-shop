from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from .models import Category, PaymentInfo, Product
from .services import (
    AccountService,
    CartService,
    CheckoutService,
    OrderHistoryService,
    PricingFactory,
    ProductCatalogService,
    ShopRuleError,
    maybe_retry_unsent_telegram_alerts,
)


def welcome(request):
    maybe_retry_unsent_telegram_alerts()
    return render(request, 'shop/welcome.html')


@login_required
def home(request, category_slug=None):
    maybe_retry_unsent_telegram_alerts()
    category = None
    categories = Category.objects.all()

    if category_slug:
        category = get_object_or_404(Category, slug=category_slug)

    query = request.GET.get('q', '').strip()
    in_stock_only = request.GET.get('in_stock') == '1'
    sort_by = request.GET.get('sort', 'newest')
    if sort_by not in ProductCatalogService.SORT_OPTIONS:
        sort_by = 'newest'

    catalog_service = ProductCatalogService()
    products = catalog_service.get_products(
        category=category,
        query=query,
        in_stock_only=in_stock_only,
        sort_by=sort_by,
    )

    context = {
        'category': category,
        'categories': categories,
        'products': products,
        'query': query,
        'in_stock_only': in_stock_only,
        'sort_by': sort_by,
    }
    return render(request, 'shop/product_list.html', context)


@login_required
def product_detail(request, pk):
    product = get_object_or_404(Product, pk=pk)
    return render(request, 'shop/product_detail.html', {'product': product})


@login_required
def add_to_cart(request, pk):
    product = get_object_or_404(Product, pk=pk)
    cart_service = CartService(request)
    is_ajax = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )

    try:
        cart_service.add_product(product, quantity=1)
        summary = cart_service.get_cart_summary()
        cart_count = sum(item.get('quantity', 0) for item in summary.get('items', []))
        if is_ajax:
            return JsonResponse({
                'ok': True,
                'message': f'Added "{product.title}" to your cart.',
                'cart_count': cart_count,
            })
        messages.success(request, f'Added "{product.title}" to your cart.')
    except ShopRuleError as exc:
        if is_ajax:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
        messages.error(request, str(exc))

    return redirect('shop:cart_detail')


@login_required
def cart_detail(request):
    cart_service = CartService(request)
    cart = cart_service.get_cart_summary()

    context = {
        'cart': cart,
        'pricing_strategy': cart['strategy'],
        'bulk_threshold': PricingFactory.BULK_THRESHOLD,
        'payment_info': PaymentInfo.get_solo(),
    }
    return render(request, 'shop/cart.html', context)


@login_required
def remove_from_cart(request, item_id):
    cart_service = CartService(request)
    try:
        cart_service.remove_item(product_id=item_id)
        messages.info(request, 'Item removed from your cart.')
    except ShopRuleError as exc:
        messages.error(request, str(exc))
    return redirect('shop:cart_detail')


@login_required
def checkout(request):
    if request.method == 'POST':
        checkout_service = CheckoutService(request)
        try:
            pending_order = checkout_service.submit_order()
            return render(
                request,
                'shop/checkout_success.html',
                {
                    'order': pending_order,
                    'payment_info': PaymentInfo.get_solo(),
                },
            )
        except ShopRuleError as exc:
            messages.error(request, str(exc))
    return redirect('shop:cart_detail')


@login_required
@require_POST
def update_cart_quantity(request, item_id):
    action = request.POST.get('action')
    delta = (
        1 if action == 'increase' else -1 if action == 'decrease' else 0
    )

    if delta == 0:
        return redirect('shop:cart_detail')

    service = CartService(request)
    try:
        service.update_quantity(product_id=item_id, delta=delta)
    except ShopRuleError as exc:
        messages.error(request, str(exc))

    return redirect('shop:cart_detail')


@login_required
def order_history(request):
    service = OrderHistoryService(request.user)
    orders = service.get_completed_orders()
    return render(request, 'shop/order_history.html', {'orders': orders})


@login_required
def account_settings(request):
    password_form = SetPasswordForm(user=request.user)
    username_value = request.user.username

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'update_username':
            submitted_username = request.POST.get('username', '')
            account_service = AccountService(request.user)
            try:
                updated = account_service.update_username(submitted_username)
                messages.success(request, f'Username updated to "{updated}".')
                return redirect('shop:account_settings')
            except ShopRuleError as exc:
                messages.error(request, str(exc))
                username_value = submitted_username.strip() or request.user.username

        elif action == 'change_password':
            password_form = SetPasswordForm(user=request.user, data=request.POST)
            if password_form.is_valid():
                updated_user = password_form.save()
                update_session_auth_hash(request, updated_user)
                messages.success(request, 'Your password has been updated.')
                return redirect('shop:account_settings')
            messages.error(request, 'Please fix the password errors below.')

    return render(
        request,
        'shop/account_settings.html',
        {
            'username_value': username_value,
            'password_form': password_form,
        },
    )


@login_required
@require_POST
def bulk_update_stock(request):
    selected_ids = request.POST.getlist('selected_ids')
    if not selected_ids:
        messages.warning(request, 'Select at least one product before saving.')
        return redirect('shop:manage_products')

    updated_count = 0
    unchanged_count = 0
    errors = []

    with transaction.atomic():
        for raw_id in selected_ids:
            try:
                product_id = int(raw_id)
                new_stock = int(request.POST.get(f'stock_{product_id}', ''))
                if new_stock < 0:
                    raise ValueError('negative')
            except (TypeError, ValueError):
                errors.append(f'Invalid stock value for product #{raw_id}.')
                continue

            product = Product.objects.filter(pk=product_id).first()
            if not product:
                continue

            if product.stock == new_stock:
                unchanged_count += 1
                continue

            product.stock = new_stock
            product.save(update_fields=['stock'])
            updated_count += 1

    if errors:
        messages.error(request, ' '.join(errors))
    if updated_count:
        messages.success(request, f'Updated stock for {updated_count} product(s).')
    elif not errors:
        messages.info(request, 'No stock changes detected on the selected product(s).')

    return redirect('shop:manage_products')
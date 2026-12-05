import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from decimal import Decimal, ROUND_HALF_UP

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q

from .models import Order, OrderItem, Product

logger = logging.getLogger(__name__)


class ShopRuleError(Exception):
  """Custom domain exception raised when a shop business rule is violated."""


def send_telegram_order_alert(order_id: int) -> None:
  """Sends a Telegram notification to the shopkeeper when a pending order is submitted."""
  bot_token = '9177096289:AAFv6dlu-k523dWPZk6bDwQ_JR4Yl2rZtd4'
  chat_id = '5708137764'
  order = (
      Order.objects.select_related('buyer')
      .prefetch_related('orderitem_set__product')
      .filter(pk=order_id)
      .first()
  )

  if not order:
    return

  item_lines = []
  computed_subtotal = Decimal('0.00')
  for item in order.orderitem_set.all():
    title = item.product.title if item.product else f'Item #{item.product_id}'
    unit_price = (
        item.product.price
        if item.product and item.product.price is not None
        else Decimal('0.00')
    )
    line_total = unit_price * item.quantity
    computed_subtotal += line_total
    item_lines.append(f'• {title} x{item.quantity} ({line_total} KGS)')

  strategy = PricingFactory.get_strategy(computed_subtotal)
  final_total = strategy.calculate_total(computed_subtotal)
  items_text = '\n'.join(item_lines) if item_lines else '• No items listed'
  buyer_name = order.buyer.username if order.buyer else 'Unknown user'

  message = (
      f'🛒 New Pending Order #{order.id}\n'
      f'Student: {buyer_name}\n'
      f'Items:\n{items_text}\n'
      f'Total: {final_total} KGS\n'
      f'Action: Open /manage/ to confirm or cancel.'
  )

  url = f'https://api.telegram.org/bot{bot_token}/sendMessage'
  payload = urllib.parse.urlencode(
      {'chat_id': chat_id, 'text': message}
  ).encode('utf-8')
  req = urllib.request.Request(url, data=payload, method='POST')

  try:
    with urllib.request.urlopen(req, timeout=5) as resp:
      json.loads(resp.read().decode('utf-8'))
  except Exception:
    pass
  chat_id = '5708137764'

  order = (
      Order.objects.select_related('buyer')
      .prefetch_related('orderitem_set__product')
      .filter(pk=order_id)
      .first()
  )
  if not order:
    return

  item_lines = []
  computed_subtotal = Decimal('0.00')
  for item in order.orderitem_set.all():
    title = item.product.title if item.product else f'Item #{item.product_id}'
    unit_price = (
        item.product.price
        if item.product and item.product.price is not None
        else Decimal('0.00')
    )
    line_total = unit_price * item.quantity
    computed_subtotal += line_total
    item_lines.append(f'• {title} x{item.quantity} ({line_total} KGS)')

  strategy = PricingFactory.get_strategy(computed_subtotal)
  final_total = strategy.calculate_total(computed_subtotal)
  items_text = '\n'.join(item_lines) if item_lines else '• No items listed'
  buyer_name = order.buyer.username if order.buyer else 'Unknown user'

  message = (
      f'🛒 New Pending Order #{order.id}\n'
      f'Student: {buyer_name}\n'
      f'Items:\n{items_text}\n'
      f'Total: {final_total} KGS\n'
      f'Action: Open https://ucashop.pythonanywhere.com/manage/ to confirm or cancel.'
  )

  url = f'https://api.telegram.org/bot{bot_token}/sendMessage'
  payload = urllib.parse.urlencode(
      {'chat_id': chat_id, 'text': message}
  ).encode('utf-8')
  req = urllib.request.Request(url, data=payload, method='POST')

  last_err = None
  for attempt in range(1, 4):
    try:
      with urllib.request.urlopen(req, timeout=15) as resp:
        body = json.loads(resp.read().decode('utf-8'))
      if body.get('ok'):
        Order.objects.filter(pk=order_id, telegram_notified=False).update(
            telegram_notified=True
        )
        return
      last_err = RuntimeError(f'Telegram API returned ok=False: {body}')
    except Exception as exc:
      last_err = exc
      if attempt < 3:
        time.sleep(1)
  logger.error(
      "Failed to send Telegram order alert for order #%s after 3 attempts: %s",
      order_id,
      last_err,
  )



def retry_unsent_telegram_alerts(limit: int = 20) -> int:
  """Retries Telegram alerts for pending orders not yet marked as notified."""
  pending_ids = list(
      Order.objects.filter(
          status=Order.STATUS_PENDING_PAYMENT,
          telegram_notified=False,
      )
      .order_by('id')
      .values_list('id', flat=True)[:limit]
  )
  sent_count = 0
  for oid in pending_ids:
    send_telegram_order_alert(oid)
    if Order.objects.filter(pk=oid, telegram_notified=True).exists():
      sent_count += 1
  return sent_count

_LAST_TELEGRAM_RETRY_TS = 0.0
_TELEGRAM_RETRY_LOCK = threading.Lock()


def maybe_retry_unsent_telegram_alerts(cooldown_seconds: int = 120) -> None:
  """Triggers a background retry at most once per cooldown window if unsent orders exist."""
  global _LAST_TELEGRAM_RETRY_TS
  now = time.monotonic()
  with _TELEGRAM_RETRY_LOCK:
    if now - _LAST_TELEGRAM_RETRY_TS < cooldown_seconds:
      return
    has_unsent = Order.objects.filter(
        status=Order.STATUS_PENDING_PAYMENT,
        telegram_notified=False,
    ).exists()
    if not has_unsent:
      return
    _LAST_TELEGRAM_RETRY_TS = now

  retry_unsent_telegram_alerts(limit=3)

class AccountService:
  """Handles profile and credential updates for students and staff."""

  USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_]+$')

  def __init__(self, user):
    self.user = user

  def update_username(self, new_username: str) -> str:
    cleaned = (new_username or '').strip()
    if not cleaned:
      raise ShopRuleError('Username cannot be empty.')

    if cleaned == self.user.username:
      raise ShopRuleError('That is already your current username.')

    if len(cleaned) > 150:
      raise ShopRuleError('Username must be 150 characters or fewer.')

    if not self.USERNAME_PATTERN.fullmatch(cleaned):
      raise ShopRuleError(
          'Username may only contain letters, numbers, and underscores.'
      )

    if (
        User.objects.filter(username__iexact=cleaned)
        .exclude(pk=self.user.pk)
        .exists()
    ):
      raise ShopRuleError('That username is already taken.')

    self.user.username = cleaned
    self.user.save(update_fields=['username'])
    return cleaned


# =========================================================
# 1. ABSTRACTION & POLYMORPHISM: Pricing Strategy Hierarchy
# =========================================================
class PricingStrategy(ABC):
  """Abstract base class defining the contract for order total calculation."""

  @property
  @abstractmethod
  def name(self) -> str:
    """Human-readable label describing the applied pricing rule."""

  @abstractmethod
  def calculate_total(self, subtotal: Decimal) -> Decimal:
    """Return final payable total in KGS after applying strategy rules."""

  def get_discount_amount(self, subtotal: Decimal) -> Decimal:
    """Return the exact KGS discount deducted from the subtotal."""
    subtotal = Decimal(subtotal)
    discount = subtotal - self.calculate_total(subtotal)
    return discount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class StandardPricing(PricingStrategy):
  """Default pricing strategy for orders below the bulk discount threshold."""

  @property
  def name(self) -> str:
    return 'Standard Pricing'

  def calculate_total(self, subtotal: Decimal) -> Decimal:
    return Decimal(subtotal).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class BulkDiscountPricing(PricingStrategy):
  """Applies a percentage discount when an order reaches the KGS threshold."""

  def __init__(
      self,
      threshold: Decimal = Decimal('800.00'),
      discount_rate: Decimal = Decimal('0.05'),
  ):
    self._threshold = Decimal(threshold)
    self._discount_rate = Decimal(discount_rate)

  @property
  def threshold(self) -> Decimal:
    return self._threshold

  @property
  def discount_rate(self) -> Decimal:
    return self._discount_rate

  @property
  def name(self) -> str:
    percent = int(self._discount_rate * 100)
    return f'Bulk Order Discount ({percent}% off >= {self._threshold} KGS)'

  def calculate_total(self, subtotal: Decimal) -> Decimal:
    subtotal = Decimal(subtotal)
    if subtotal >= self._threshold:
      discounted = subtotal * (Decimal('1.00') - self._discount_rate)
      return discounted.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return subtotal.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class PricingFactory:
  """Selects the appropriate PricingStrategy polymorphically based on subtotal."""

  BULK_THRESHOLD = Decimal('800.00')
  BULK_RATE = Decimal('0.05')

  @classmethod
  def get_strategy(cls, subtotal: Decimal) -> PricingStrategy:
    if Decimal(subtotal) >= cls.BULK_THRESHOLD:
      return BulkDiscountPricing(
          threshold=cls.BULK_THRESHOLD, discount_rate=cls.BULK_RATE
      )
    return StandardPricing()


# =========================================================
# 2. SESSION CART & TRANSACTIONAL CHECKOUT SERVICES
# =========================================================
class CartService:
  """Manages active shopping cart items in the user's session without creating Orders yet."""

  SESSION_KEY = 'cart'

  def __init__(self, request):
    self.request = request
    self.user = request.user
    if not self.user or not self.user.is_authenticated:
      raise ShopRuleError('You must be logged in to manage a cart.')

  def _get_raw_cart(self) -> dict[str, int]:
    raw = self.request.session.get(self.SESSION_KEY, {})
    if not isinstance(raw, dict):
      return {}
    cleaned: dict[str, int] = {}
    for product_id, qty in raw.items():
      try:
        qty_int = int(qty)
        if qty_int > 0:
          cleaned[str(product_id)] = qty_int
      except (TypeError, ValueError):
        continue
    return cleaned

  def _save_raw_cart(self, cart_data: dict[str, int]) -> None:
    self.request.session[self.SESSION_KEY] = cart_data
    self.request.session.modified = True

  def clear_cart(self) -> None:
    if self.SESSION_KEY in self.request.session:
      del self.request.session[self.SESSION_KEY]
      self.request.session.modified = True

  def _validate_stock(self, product: Product, desired_qty: int) -> None:
    if product.stock <= 0:
      raise ShopRuleError(f'"{product.title}" is currently out of stock.')
    if desired_qty > product.stock:
      raise ShopRuleError(
          f'Only {product.stock} unit(s) of "{product.title}" left in stock.'
      )

  def add_product(self, product: Product, quantity: int = 1) -> None:
    if quantity <= 0:
      raise ShopRuleError('Quantity must be at least 1.')

    cart = self._get_raw_cart()
    key = str(product.pk)
    new_qty = cart.get(key, 0) + quantity
    self._validate_stock(product, new_qty)

    cart[key] = new_qty
    self._save_raw_cart(cart)

  def update_quantity(
      self,
      product_id: int | None = None,
      delta: int = 0,
      *,
      item_id: int | None = None,
  ) -> None:
    target_id = product_id if product_id is not None else item_id
    if target_id is None:
      raise ShopRuleError('Cart item not found.')

    cart = self._get_raw_cart()
    key = str(target_id)
    if key not in cart:
      raise ShopRuleError('Cart item not found.')

    new_qty = cart[key] + delta
    if new_qty <= 0:
      del cart[key]
      self._save_raw_cart(cart)
      return

    product = Product.objects.filter(pk=target_id).first()
    if not product:
      del cart[key]
      self._save_raw_cart(cart)
      raise ShopRuleError('That product is no longer available.')

    self._validate_stock(product, new_qty)
    cart[key] = new_qty
    self._save_raw_cart(cart)

  def remove_item(
      self,
      product_id: int | None = None,
      *,
      item_id: int | None = None,
  ) -> None:
    target_id = product_id if product_id is not None else item_id
    if target_id is None:
      raise ShopRuleError('Cart item not found.')

    cart = self._get_raw_cart()
    key = str(target_id)
    if key not in cart:
      raise ShopRuleError('Cart item not found.')
    del cart[key]
    self._save_raw_cart(cart)

  def get_cart_summary(self) -> dict:
    cart = self._get_raw_cart()
    if not cart:
      return {
          'items': [],
          'items_count': 0,
          'subtotal': Decimal('0.00'),
          'discount_amount': Decimal('0.00'),
          'total': Decimal('0.00'),
          'strategy': None,
      }

    product_ids = [int(pid) for pid in cart.keys()]
    products_by_id = {
        p.pk: p for p in Product.objects.filter(pk__in=product_ids)
    }

    items = []
    subtotal = Decimal('0.00')
    items_count = 0
    changed = False

    for pid_str, qty in list(cart.items()):
      pid = int(pid_str)
      product = products_by_id.get(pid)
      if not product:
        del cart[pid_str]
        changed = True
        continue

      line_total = (product.price * qty).quantize(
          Decimal('0.01'), rounding=ROUND_HALF_UP
      )
      subtotal += line_total
      items_count += qty
      items.append({
          'product': product,
          'product_id': product.pk,
          'quantity': qty,
          'line_total': line_total,
      })

    if changed:
      self._save_raw_cart(cart)

    strategy = PricingFactory.get_strategy(subtotal)
    total = strategy.calculate_total(subtotal)
    discount_amount = strategy.get_discount_amount(subtotal)

    return {
        'items': items,
        'items_count': items_count,
        'subtotal': subtotal.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
        'discount_amount': discount_amount,
        'total': total,
        'strategy': strategy,
    }


class CheckoutService:
  """Creates real pending Orders only when the user submits checkout."""

  def __init__(self, request):
    self.request = request
    self.user = request.user
    if not self.user or not self.user.is_authenticated:
      raise ShopRuleError('You must be logged in to checkout.')

  @transaction.atomic
  def submit_order(self) -> Order:
    """Validates cart items and creates a pending Order + OrderItems atomically."""
    cart_service = CartService(self.request)
    raw_cart = cart_service._get_raw_cart()
    if not raw_cart:
      raise ShopRuleError('Your cart is empty.')

    product_ids = [int(pid) for pid in raw_cart.keys()]
    locked_products = {
        p.pk: p
        for p in Product.objects.select_for_update().filter(pk__in=product_ids)
    }

    validated_lines: list[tuple[Product, int]] = []
    for pid_str, qty in raw_cart.items():
      pid = int(pid_str)
      product = locked_products.get(pid)
      if not product:
        raise ShopRuleError('One of the items in your cart no longer exists.')
      if qty <= 0:
        continue
      if product.stock <= 0:
        raise ShopRuleError(f'"{product.title}" is currently out of stock.')
      if qty > product.stock:
        raise ShopRuleError(
            f'Insufficient stock for "{product.title}" '
            f'(available: {product.stock}, requested: {qty}).'
        )
      validated_lines.append((product, qty))

    if not validated_lines:
      raise ShopRuleError('Cannot checkout an empty cart.')

    order = Order.objects.create(
        buyer=self.user,
        status=Order.STATUS_PENDING_PAYMENT,
        is_completed=False,
    )

    for product, qty in validated_lines:
      OrderItem.objects.create(
          order=order,
          product=product,
          quantity=qty,
      )

    cart_service.clear_cart()
    order.status = Order.STATUS_PENDING_PAYMENT
    order.is_completed = False
    order.save(update_fields=['status', 'is_completed'])
    transaction.on_commit(
        lambda order_id=order.id: send_telegram_order_alert(order_id)
    )
    return order

  @staticmethod
  @transaction.atomic
  def confirm_order(order_id: int) -> Order:
    """Confirms a pending order, deducts product stock atomically, and completes it."""
    order = (
        Order.objects.select_for_update()
        .prefetch_related('orderitem_set__product')
        .filter(pk=order_id)
        .first()
    )
    if not order:
      raise ShopRuleError('Order not found.')

    if order.status == Order.STATUS_COMPLETED or order.is_completed:
      raise ShopRuleError(f'Order #{order.id} is already confirmed.')

    if order.status != Order.STATUS_PENDING_PAYMENT:
      raise ShopRuleError('Only pending orders can be confirmed.')

    items = list(order.orderitem_set.all())
    if not items:
      raise ShopRuleError('Cannot confirm an empty order.')

    product_ids = [item.product_id for item in items if item.product_id]
    locked_products = {
        p.id: p
        for p in Product.objects.select_for_update().filter(id__in=product_ids)
    }

    for item in items:
      product = locked_products.get(item.product_id)
      if not product:
        raise ShopRuleError(
            f'Product for "{item}" no longer exists; cannot confirm order.'
        )
      if item.quantity > product.stock:
        raise ShopRuleError(
            f'Insufficient stock for "{product.title}" '
            f'(available: {product.stock}, requested: {item.quantity}).'
        )

    for item in items:
      product = locked_products[item.product_id]
      product.stock -= item.quantity
      product.save(update_fields=['stock'])

    order.status = Order.STATUS_COMPLETED
    order.is_completed = True
    order.save(update_fields=['status', 'is_completed'])
    return order

  @staticmethod
  @transaction.atomic
  def cancel_order(order_id: int) -> Order:
    """Declines/cancels a pending order without modifying product stock."""
    order = (
        Order.objects.select_for_update()
        .filter(pk=order_id)
        .first()
    )
    if not order:
      raise ShopRuleError('Order not found.')

    if order.status == Order.STATUS_COMPLETED or order.is_completed:
      raise ShopRuleError(
          f'Order #{order.id} is already completed and cannot be cancelled.'
      )

    if order.status == Order.STATUS_CANCELLED:
      raise ShopRuleError(f'Order #{order.id} is already cancelled.')

    if order.status != Order.STATUS_PENDING_PAYMENT:
      raise ShopRuleError('Only pending orders can be cancelled.')

    order.status = Order.STATUS_CANCELLED
    order.is_completed = False
    order.save(update_fields=['status', 'is_completed'])
    return order


class OrderHistoryService:
  """Retrieves submitted (pending, completed, or cancelled) orders for the authenticated buyer."""

  def __init__(self, user):
    if not user or not user.is_authenticated:
      raise ShopRuleError('You must be logged in to view order history.')
    self.user = user

  def get_completed_orders(self):
    return (
        Order.objects.filter(
            buyer=self.user,
            status__in=[
                Order.STATUS_PENDING_PAYMENT,
                Order.STATUS_COMPLETED,
                Order.STATUS_CANCELLED,
            ],
        )
        .prefetch_related('orderitem_set__product')
        .order_by('-created_at', '-id')
    )


# =========================================================
# 3. CATALOG QUERY SERVICE: Filtering & Sorting
# =========================================================
class ProductCatalogService:
  """Encapsulates product catalog filtering (category, search, stock) and sorting."""

  SORT_OPTIONS = {
      'newest': '-created_at',
      'price_asc': 'price',
      'price_desc': '-price',
  }

  def get_products(
      self,
      category=None,
      query: str | None = None,
      in_stock_only: bool = False,
      sort_by: str = 'newest',
  ):
    queryset = Product.objects.select_related('category').all()

    if category is not None:
      queryset = queryset.filter(category=category)

    if query:
      cleaned_query = query.strip()
      if cleaned_query:
        queryset = queryset.filter(
            Q(title__icontains=cleaned_query)
            | Q(description__icontains=cleaned_query)
        )

    if in_stock_only:
      queryset = queryset.filter(stock__gt=0)

    order_field = self.SORT_OPTIONS.get(sort_by, '-created_at')
    return queryset.order_by(order_field, '-id')

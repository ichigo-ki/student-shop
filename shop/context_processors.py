from .models import PaymentInfo


def shop_status(request):
    payment_info = PaymentInfo.get_solo()
    return {
        'shop_is_open': payment_info.is_open,
    }
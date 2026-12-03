"""Read-only sales history and separate currency totals."""
from decimal import Decimal
from datetime import datetime


def sales_view(state):
    names={p['id']:p['name'] for p in state.get('catalog',{}).get('products',[])}
    totals={'chaos':Decimal(0),'divine':Decimal(0)}
    rows=[]
    for sale in state['workflow'].get('sales',[]):
        if sale.get('status')!='sold': continue
        price=sale['price']; currency=price['currency']
        amount=(Decimal(price['numerator'])/Decimal(price['denominator']) if price.get('denominator')
                else Decimal(price['amount']))
        if currency in totals: totals[currency]+=amount
        try: detected=datetime.fromisoformat(sale['time']).astimezone().strftime('%d %b %H:%M:%S')
        except (KeyError,ValueError): detected='Unknown time'
        rows.append(dict(id=sale['id'],product=sale.get('product_name') or names.get(sale['product_id'],sale['name']),
                         name=sale['name'],time=detected,price=price['amount']+' '+currency,
                         evidence=sale.get('evidence','Recorded sale')))
    def display(value):
        text=format(value,'f')
        return text.rstrip('0').rstrip('.') if '.' in text else text
    return dict(rows=list(reversed(rows)),totals={k:display(v) for k,v in totals.items()})

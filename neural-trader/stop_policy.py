"""Editable user stop policy. Invalid settings fail closed."""
import json
from decimal import Decimal

DEFAULT = {'profit_target_usdt':'1000','max_loss_usdt':'0','max_drawdown_pct':'0',
           'max_runtime_minutes':'0','below_minimum':True,
           'profit_action':'sell_to_usdt','loss_action':'hold_assets'}


def validate(value):
    if not isinstance(value,dict):
        raise ValueError('停止條件格式錯誤')
    result={**DEFAULT,**value}
    for key in ('profit_target_usdt','max_loss_usdt','max_drawdown_pct','max_runtime_minutes'):
        number=Decimal(str(result[key]))
        maximum=Decimal('100') if key=='max_drawdown_pct' else Decimal('1000000000')
        if not number.is_finite() or not 0<=number<=maximum:
            raise ValueError('停止條件超出範圍：'+key)
        result[key]=str(number)
    if not isinstance(result['below_minimum'],bool):
        raise ValueError('最低單額停止設定錯誤')
    if any(result[key] not in ('sell_to_usdt','hold_assets') for key in ('profit_action','loss_action')):
        raise ValueError('停止後動作設定錯誤')
    return {key:result[key] for key in DEFAULT}


def load(path):
    if not path.exists():
        return dict(DEFAULT)
    return validate(json.loads(path.read_text(encoding='utf-8')))


def reason(policy, equity, initial, peak, elapsed_minutes):
    gain=equity-initial
    target=Decimal(policy['profit_target_usdt'])
    loss=Decimal(policy['max_loss_usdt'])
    drawdown=Decimal(policy['max_drawdown_pct'])
    runtime=Decimal(policy['max_runtime_minutes'])
    if target>0 and gain>=target:
        return 'profit_target_1000_usdt' if target==1000 else 'profit_target_usdt'
    if loss>0 and -gain>=loss:
        return 'max_loss_usdt'
    if drawdown>0 and peak>0 and (peak-equity)/peak*100>=drawdown:
        return 'max_drawdown_pct'
    if runtime>0 and Decimal(str(elapsed_minutes))>=runtime:
        return 'max_runtime_minutes'
    return None

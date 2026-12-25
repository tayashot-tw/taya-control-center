"""Validated data-only updates. Each decision uses one immutable rule set."""
from dataclasses import asdict, dataclass
import json
import math
import re
import time

from safe_storage import atomic_json


@dataclass(frozen=True)
class Rules:
    version: str = '2.3.4'
    confidence_power: float = 2
    reprice_fee_fraction: float = 1
    schema: int = 1

    @classmethod
    def parse(cls, value):
        if not isinstance(value, dict) or set(value) != set(asdict(cls())):
            raise ValueError('策略欄位不符')
        if type(value['schema']) is not int or value['schema'] != 1:
            raise ValueError('策略格式版本不支援')
        if not isinstance(value['version'], str) or not re.fullmatch(
                r'[A-Za-z0-9][A-Za-z0-9_.-]{0,39}', value['version']):
            raise ValueError('策略版本名稱無效')
        for field, lower, upper in [('confidence_power', 1, 3), ('reprice_fee_fraction', 0, 1)]:
            n = value[field]
            if type(n) not in (int, float) or not lower <= n <= upper or not math.isfinite(n):
                raise ValueError('策略參數超出範圍')
        return cls(**value)


def unique_fields(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError('重複的策略欄位')
    return result


def read_config(path):
    with path.open('rb') as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError('策略檔案過大')
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_fields)


class StrategyUpdates:
    def __init__(self, directory):
        self.request = directory / 'strategy-request.json'
        self.status = directory / 'strategy-status.json'
        self.active = Rules()
        self.previous = None
        self.handled = None
        if self.status.exists():
            # Never silently revert a customized live strategy after a restart.
            saved = read_config(self.status)
            self.active = Rules.parse(saved['active'])
            if saved['previous'] is not None:
                self.previous = Rules.parse(saved['previous'])
            self.handled = saved['request_id']

    def for_decision(self):
        """Called by the sole ledger owner, after reconciliation, before inference."""
        if not self.request.exists():
            return self.active
        try:
            request = read_config(self.request)
            token = request['request_id']
            if not isinstance(token, str) or not re.fullmatch('[a-f0-9]{32}', token):
                raise ValueError('更新識別碼無效')
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return self.active
        if token == self.handled:
            return self.active
        candidate, previous = self.active, self.previous
        try:
            update = json.loads(request['rules'], object_pairs_hook=unique_fields)
            candidate = Rules.parse(update)
            if candidate != self.active:
                previous = self.active
            phase = 'applied'
        except (ValueError, TypeError, KeyError, RecursionError):
            phase = 'rejected'
        try:
            atomic_json(self.status, dict(request_id=token, phase=phase, time=time.time(),
                        active=asdict(candidate), previous=asdict(previous) if previous else None))
        except OSError:
            return self.active
        self.active, self.previous, self.handled = candidate, previous, token
        return self.active

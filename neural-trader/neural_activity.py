"""Bounded measurements from real simulation steps; no synthetic activity."""
import json
import time
import uuid
from pathlib import Path
from safe_storage import atomic_json


class ActivityPublisher:
    def __init__(self,directory):
        self.path=Path(directory)/'neural_activity.json'
        self.frames=[]
        self.session=uuid.uuid4().hex
        self.error=None

    def publish(self,frame):
        # Monitoring failures must never interrupt order reconciliation or trading.
        try:
            record={**frame,'observed_at':time.time()}
            self.frames.append(record)
            self.frames=self.frames[-24:]
            data={'session':self.session,'time':record['observed_at'],
                  'source':'measured_gpu_lif','frames':self.frames}
            atomic_json(self.path,data)
            self.error=None
        except (OSError,ValueError,TypeError):
            self.error='神經活動監測寫入失敗'


def read_activity(directory):
    try:
        path=Path(directory)/'neural_activity.json'
        if path.stat().st_size>100000:
            return None
        data=json.loads(path.read_text(encoding='utf-8'))
        if data.get('source')!='measured_gpu_lif' or not isinstance(data.get('frames'),list):
            return None
        return data
    except (OSError,ValueError,TypeError):
        return None

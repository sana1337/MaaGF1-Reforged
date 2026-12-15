"""Read complete resource number cells and require consecutive stable snapshots."""
import time
from .core import KEYS

ROIS = ((525,23,138,32), (715,23,135,32), (905,23,133,32), (1093,23,134,32))

def read_stock(bridge, attempts=5):
    previous = None
    problem = '尚未取得连续读数'
    for attempt in range(attempts):
        image = bridge.screen()
        current = {}
        for key, roi in zip(KEYS, ROIS):
            # Each ROI already isolates one number. Detection can split touching
            # digits into overlapping boxes; recognize the whole cell instead.
            hits = bridge.ocr(r'^\d{1,7}$', roi, image, only_rec=True)
            if len(hits) != 1 or not hits[0].text.isdecimal():
                problem = '无法唯一读取 ' + key
                break
            current[key] = int(hits[0].text)
        if len(current) != len(KEYS):
            previous = None
        elif previous is not None and all(abs(previous[k]-current[k]) <= 20 for k in KEYS):
            return current
        else:
            if previous is not None:
                problem = '连续两次读数不一致'
            previous = current
        bridge.progress.event('stock_read_retry', {'attempt':attempt+1, 'reason':problem})
        if attempt+1 < attempts:
            time.sleep(.6)
    bridge.fail(f'资源连续 {attempts} 次识别仍未稳定：{problem}')

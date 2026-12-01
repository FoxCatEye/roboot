import cv2
import numpy as np


def imread(path, flags=cv2.IMREAD_COLOR):
    try:
        with open(path, 'rb') as f:
            data = f.read()
        nparr = np.frombuffer(data, np.uint8)
        return cv2.imdecode(nparr, flags)
    except Exception:
        return None


def imwrite(path, img, params=None):
    try:
        ext = '.' + path.rsplit('.', 1)[-1].lower() if '.' in path else '.png'
        if params is None:
            params = []
        ok, buf = cv2.imencode(ext, img, params)
        if ok:
            with open(path, 'wb') as f:
                f.write(buf.tobytes())
            return True
    except Exception:
        pass
    return False

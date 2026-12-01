import cv2
import numpy as np
import os
import logging
from core.img_utils import imread as _imread

logger = logging.getLogger(__name__)


class CVMatcher:
    def __init__(self, target_w=1920, target_h=1080, threshold=0.8, dedup_dist=50):
        self.target_w = target_w
        self.target_h = target_h
        self.threshold = threshold
        self.dedup_dist = dedup_dist

    def _resize_to_target(self, img):
        h, w = img.shape[:2]
        if w != self.target_w or h != self.target_h:
            return cv2.resize(img, (self.target_w, self.target_h))
        return img

    def find_all(self, image_path, template_path, threshold=None, roi=None):
        if threshold is None:
            threshold = self.threshold
        img = _imread(image_path)
        template = _imread(template_path)
        if img is None or template is None:
            logger.error(f"Cannot read image or template: {image_path}, {template_path}")
            return []

        orig_h, orig_w = img.shape[:2]

        # 若指定 ROI，先裁剪到该区域再匹配（避免误匹配到区域外的同类目标）。
        # 裁剪后保持原分辨率匹配（不缩放）——因为模板是按原分辨率截取的，
        # 若把裁剪区缩放回 target 会放大数倍导致匹配失败。
        if roi is not None:
            x1, y1, x2, y2 = roi
            x1 = max(0, int(x1)); y1 = max(0, int(y1))
            x2 = min(orig_w, int(x2)); y2 = min(orig_h, int(y2))
            if x2 <= x1 or y2 <= y1:
                return []
            crop_w, crop_h = x2 - x1, y2 - y1
            # ROI 区域小于模板（matchTemplate 要求模板 ≤ 图），直接视为无匹配
            th_h, th_w = template.shape[:2]
            if crop_h < th_h or crop_w < th_w:
                return []
            img_crop = img[y1:y2, x1:x2]
            match_img = img_crop
        else:
            crop_w, crop_h = orig_w, orig_h
            match_img = self._resize_to_target(img)

        result = cv2.matchTemplate(match_img, template, cv2.TM_CCOEFF_NORMED)
        th, w = template.shape[:2]
        locations = np.where(result >= threshold)

        raw = []
        for pt in zip(*locations[::-1]):
            raw.append((pt[0], pt[1], result[pt[1], pt[0]]))
        raw.sort(key=lambda x: -x[2])

        matches = []
        for x, y, conf in raw:
            cx, cy = x + w // 2, y + th // 2
            too_close = False
            for m in matches:
                if abs(cx - m["x"]) < self.dedup_dist and abs(cy - m["y"]) < self.dedup_dist:
                    too_close = True
                    break
            if not too_close:
                if roi is not None:
                    # 裁剪区原分辨率下的坐标 → 映射回全图
                    orig_cx = int(x1 + cx)
                    orig_cy = int(y1 + cy)
                    # target 全图坐标（点击用，假设全图 target 即原图）
                    abs_cx = orig_cx
                    abs_cy = orig_cy
                else:
                    abs_cx, abs_cy = cx, cy
                    orig_cx = int(cx * orig_w / self.target_w)
                    orig_cy = int(cy * orig_h / self.target_h)
                matches.append({
                    "x": abs_cx, "y": abs_cy,
                    "orig_x": orig_cx, "orig_y": orig_cy,
                    "conf": float(conf),
                    "img_w": orig_w, "img_h": orig_h
                })

        matches.sort(key=lambda m: m["x"])
        return matches

    def find_best(self, image_path, template_path, threshold=None, roi=None):
        if threshold is None:
            threshold = self.threshold
        if roi is None:
            # 两阶段：缩略图粗定位 + 邻域精匹配（大幅加速全图匹配）
            r = self._find_best_coarse_to_fine(image_path, template_path, threshold)
            if r is not None:
                return r
        matches = self.find_all(image_path, template_path, threshold, roi=roi)
        if not matches:
            return None
        return max(matches, key=lambda m: m["conf"])

    def _find_best_coarse_to_fine(self, image_path, template_path, threshold):
        """缩略图粗匹配 + 局部精匹配，返回 best match dict 或 None（找不到才回退全图）。"""
        img = _imread(image_path)
        template = _imread(template_path)
        if img is None or template is None:
            return None
        orig_h, orig_w = img.shape[:2]
        img_t = self._resize_to_target(img)
        th, tw = template.shape[:2]
        if img_t.shape[0] < th or img_t.shape[1] < tw:
            return None
        # 阶段1：缩到 1/4 粗定位
        scale = 4
        sw, sh = max(1, self.target_w // scale), max(1, self.target_h // scale)
        small_img = cv2.resize(img_t, (sw, sh))
        stw, sth = max(1, tw // scale), max(1, th // scale)
        small_tpl = cv2.resize(template, (stw, sth))
        res = cv2.matchTemplate(small_img, small_tpl, cv2.TM_CCOEFF_NORMED)
        _, _, _, maxloc = cv2.minMaxLoc(res)
        # 粗坐标 → 全图 target 坐标
        cx = int(maxloc[0] * scale) + tw // 2
        cy = int(maxloc[1] * scale) + th // 2
        # 阶段2：邻域精匹配
        pad = max(th, tw) * 2
        x1 = max(0, cx - pad); y1 = max(0, cy - pad)
        x2 = min(self.target_w, cx + pad); y2 = min(self.target_h, cy + pad)
        region = img_t[y1:y2, x1:x2]
        if region.shape[0] < th or region.shape[1] < tw:
            return None
        res2 = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
        _, maxv, _, maxloc2 = cv2.minMaxLoc(res2)
        if maxv < threshold:
            return None
        fx = x1 + maxloc2[0] + tw // 2
        fy = y1 + maxloc2[1] + th // 2
        return {
            "x": fx, "y": fy,
            "orig_x": int(fx * orig_w / self.target_w),
            "orig_y": int(fy * orig_h / self.target_h),
            "conf": float(maxv),
            "img_w": orig_w, "img_h": orig_h,
        }

    def find_button_below(self, buttons, anchor, max_x_diff=180, max_y_diff=700):
        candidates = []
        for btn in buttons:
            if abs(btn["x"] - anchor["x"]) < max_x_diff and \
               btn["y"] > anchor["y"] and \
               (btn["y"] - anchor["y"]) < max_y_diff:
                candidates.append(btn)
        if candidates:
            return min(candidates, key=lambda b: b["y"] - anchor["y"])
        return None

    def find_in_array(self, screenshot_path, template_paths, threshold=None):
        results = {}
        for name, tpath in template_paths:
            if os.path.exists(tpath):
                matches = self.find_all(screenshot_path, tpath, threshold)
                if matches:
                    results[name] = matches
        return results

import logging

logger = logging.getLogger(__name__)


class CoordinateConverter:
    def __init__(self, target_w=1920, target_h=1080):
        self.target_w = target_w
        self.target_h = target_h

    def scale_to_target(self, img_w, img_h, x, y):
        sx = int(x * self.target_w / img_w)
        sy = int(y * self.target_h / img_h)
        return sx, sy

    def scale_from_target(self, img_w, img_h, x, y):
        sx = int(x * img_w / self.target_w)
        sy = int(y * img_h / self.target_h)
        return sx, sy

    def landscape_to_portrait(self, x, y, screen_w=1920, screen_h=1080):
        px = screen_h - y
        py = x
        return px, py

    def portrait_to_landscape(self, px, py, screen_w=1920, screen_h=1080):
        x = py
        y = screen_h - px
        return x, y

    def is_portrait(self, img_w, img_h):
        return img_h > img_w

    def normalize(self, img_w, img_h, x, y):
        if img_w == self.target_w and img_h == self.target_h:
            return x, y
        if self.is_portrait(img_w, img_h):
            scaled_x = int(x * self.target_h / img_w)
            scaled_y = int(y * self.target_w / img_h)
            return self.portrait_to_landscape(scaled_x, scaled_y, self.target_w, self.target_h)
        else:
            return self.scale_to_target(img_w, img_h, x, y)

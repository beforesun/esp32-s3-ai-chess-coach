"""Camera geometry, empty-square model, and the labeled overlay."""

from __future__ import annotations

from dataclasses import dataclass

import chess
import cv2
import numpy as np


def order_board_corners(points: np.ndarray) -> list[tuple[float, float]]:
    """a1, h1, h8, a8, with White toward the bottom of the picture."""
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    total = pts[:, 0] + pts[:, 1]
    difference = pts[:, 0] - pts[:, 1]
    a8 = pts[int(np.argmin(total))]
    h1 = pts[int(np.argmax(total))]
    h8 = pts[int(np.argmax(difference))]
    a1 = pts[int(np.argmin(difference))]
    return [tuple(map(float, a1)), tuple(map(float, h1)), tuple(map(float, h8)), tuple(map(float, a8))]


def corner_cycles(points: np.ndarray) -> list[list[tuple[float, float]]]:
    """Every rotation and both directions around the board outline."""
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    center = pts.mean(axis=0)
    angles = np.arctan2(pts[:, 1] - center[1], pts[:, 0] - center[0])
    ordered = pts[np.argsort(angles)]
    cycles: list[list[tuple[float, float]]] = []
    for direction in (ordered, ordered[::-1]):
        for shift in range(4):
            ring = np.roll(direction, shift, axis=0)
            cycles.append([tuple(map(float, point)) for point in ring])
    return cycles


def _edge_score(calibration: BoardCalibration, image: np.ndarray) -> float:
    """High when the crowded ranks are the first two and the last two."""
    warped = calibration.warp(image)
    gray = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    cell = calibration.warp_size / 8.0
    scores = []
    for rank in range(8):
        y0 = int((7 - rank) * cell)
        y1 = max(y0 + 1, int((8 - rank) * cell))
        scores.append(float(cv2.Laplacian(gray[y0:y1], cv2.CV_64F).var()))
    edges = scores[0] + scores[1] + scores[6] + scores[7]
    middle = scores[2] + scores[3] + scores[4] + scores[5]
    return edges - middle


def calibrate_starting_view(image: np.ndarray, warp_size: int) -> BoardCalibration | None:
    """Pick the facing where the pieces match the starting position."""
    outline = _board_outline(image)
    if outline is None:
        return None
    best: BoardCalibration | None = None
    best_score = 0.0
    for corners in corner_cycles(outline):
        candidate = BoardCalibration(corners=corners, warp_size=warp_size)
        score = _edge_score(candidate, image)
        if score > best_score:
            best = candidate
            best_score = score
    if best is None or best_score < 40:
        return None
    try:
        best.fit_reference(image)
    except ValueError:
        best.fit_reference(image, minimum_gap=-1e9)
    return best


def _board_outline(image: np.ndarray) -> np.ndarray | None:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    squares = _square_boxes(gray)
    if len(squares) >= 16:
        widths = np.array([box[2] for box in squares], dtype=np.float32)
        heights = np.array([box[3] for box in squares], dtype=np.float32)
        cell = float(np.median(np.concatenate([widths, heights])))
        centers = np.array(
            [[box[0] + box[2] / 2.0, box[1] + box[3] / 2.0] for box in squares],
            dtype=np.float32,
        )
        rect = cv2.minAreaRect(centers)
        box = cv2.boxPoints(rect)
        center = box.mean(axis=0)
        direction = box - center
        length = np.linalg.norm(direction, axis=1, keepdims=True)
        expanded = box + direction / np.maximum(length, 1.0) * (cell * 0.9)
        height, width = gray.shape
        span = expanded.max(axis=0) - expanded.min(axis=0)
        if span[0] > width * 0.25 and span[1] > height * 0.25:
            return expanded
    return None


def _square_boxes(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 4
    )
    contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[tuple[int, int, int, int]] = []
    for contour in contours:
        x, y, width, height = cv2.boundingRect(contour)
        area = width * height
        if area < 80 or area > 900:
            continue
        ratio = width / float(height)
        if ratio < 0.7 or ratio > 1.4:
            continue
        if cv2.contourArea(contour) < 0.45 * area:
            continue
        boxes.append((x, y, width, height))
    return boxes


def is_light_square(square: int) -> bool:
    return (chess.square_file(square) + chess.square_rank(square)) % 2 == 1


def square_bounds(square: int, warp_size: int) -> tuple[int, int, int, int]:
    cell = warp_size / 8.0
    file = chess.square_file(square)
    rank = chess.square_rank(square)
    x0 = int(round(file * cell))
    y0 = int(round((7 - rank) * cell))
    x1 = int(round((file + 1) * cell))
    y1 = int(round((8 - rank) * cell))
    return x0, y0, x1, y1


def center_crop(image: np.ndarray, square: int, warp_size: int) -> np.ndarray:
    x0, y0, x1, y1 = square_bounds(square, warp_size)
    width = max(1, x1 - x0)
    height = max(1, y1 - y0)
    cx0 = x0 + width // 4
    cy0 = y0 + height // 4
    cx1 = x1 - width // 4
    cy1 = y1 - height // 4
    if cx1 <= cx0 or cy1 <= cy0:
        return image[y0:y1, x0:x1]
    return image[cy0:cy1, cx0:cx1]


def square_feature(image: np.ndarray, square: int, warp_size: int) -> np.ndarray:
    crop = center_crop(image, square, warp_size)
    if crop.size == 0:
        return np.zeros(3, dtype=np.float32)
    return crop.astype(np.float32).mean(axis=(0, 1))


@dataclass
class BoardCalibration:
    corners: list[tuple[float, float]]
    warp_size: int = 400
    empty_light: list[float] | None = None
    empty_dark: list[float] | None = None
    occupancy_threshold: float | None = None
    reference_saved: bool = False

    def homography(self) -> np.ndarray:
        src = np.array(self.corners, dtype=np.float32)
        edge = float(self.warp_size - 1)
        dst = np.array(
            [[0, edge], [edge, edge], [edge, 0], [0, 0]],
            dtype=np.float32,
        )
        return cv2.getPerspectiveTransform(src, dst)

    def warp(self, image: np.ndarray) -> np.ndarray:
        matrix = self.homography()
        return cv2.warpPerspective(image, matrix, (self.warp_size, self.warp_size))

    def fit_reference(self, image: np.ndarray, minimum_gap: float = 12) -> None:
        warped = self.warp(image)
        start = chess.Board()
        light: list[np.ndarray] = []
        dark: list[np.ndarray] = []
        empty_distances: list[float] = []
        occupied_distances: list[float] = []
        raw: dict[int, np.ndarray] = {}
        for square in chess.SQUARES:
            feature = square_feature(warped, square, self.warp_size)
            raw[square] = feature
            if start.piece_at(square) is None:
                if is_light_square(square):
                    light.append(feature)
                else:
                    dark.append(feature)
        if not light or not dark:
            raise ValueError("The corners do not show all of the empty ranks.")
        self.empty_light = np.median(np.stack(light), axis=0).astype(float).tolist()
        self.empty_dark = np.median(np.stack(dark), axis=0).astype(float).tolist()
        for square, feature in raw.items():
            distance = self.distance(feature, square)
            if start.piece_at(square) is None:
                empty_distances.append(distance)
            else:
                occupied_distances.append(distance)
        max_empty = max(empty_distances)
        min_occupied = min(occupied_distances)
        self.occupancy_threshold = (max_empty + min_occupied) / 2
        gap = min_occupied - max_empty
        if gap < minimum_gap:
            raise ValueError(
                "The reference image does not separate empty squares from pieces. "
                "Use a sharper top-down photo of the starting position."
            )
        self.reference_saved = True

    def prototype(self, square: int) -> np.ndarray:
        if self.empty_light is None or self.empty_dark is None:
            raise ValueError("Save a starting-position reference before detecting moves.")
        values = self.empty_light if is_light_square(square) else self.empty_dark
        return np.array(values, dtype=np.float32)

    def distance(self, feature: np.ndarray, square: int) -> float:
        return float(np.linalg.norm(feature - self.prototype(square)))

    def occupancy_of(self, feature: np.ndarray, square: int) -> bool | None:
        if self.occupancy_threshold is None:
            raise ValueError("Save a starting-position reference before detecting moves.")
        distance = self.distance(feature, square)
        low = self.occupancy_threshold * 0.85
        high = self.occupancy_threshold * 1.15
        if distance < low:
            return False
        if distance > high:
            return True
        return None

    def label_points(self) -> list[dict[str, float | str]]:
        inverse = np.linalg.inv(self.homography())
        labels: list[dict[str, float | str]] = []
        for square in chess.SQUARES:
            x0, y0, x1, y1 = square_bounds(square, self.warp_size)
            center = np.array([[[((x0 + x1) / 2), ((y0 + y1) / 2)]]], dtype=np.float32)
            mapped = cv2.perspectiveTransform(center, inverse)[0, 0]
            labels.append(
                {
                    "square": chess.square_name(square),
                    "x": float(mapped[0]),
                    "y": float(mapped[1]),
                }
            )
        return labels

    def to_dict(self) -> dict:
        return {
            "corners": self.corners,
            "warp_size": self.warp_size,
            "empty_light": self.empty_light,
            "empty_dark": self.empty_dark,
            "occupancy_threshold": self.occupancy_threshold,
            "reference_saved": self.reference_saved,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "BoardCalibration":
        corners = [(float(x), float(y)) for x, y in raw["corners"]]
        calibration = cls(corners=corners, warp_size=int(raw.get("warp_size", 400)))
        calibration.empty_light = raw.get("empty_light")
        calibration.empty_dark = raw.get("empty_dark")
        calibration.occupancy_threshold = raw.get("occupancy_threshold")
        calibration.reference_saved = bool(raw.get("reference_saved"))
        return calibration


def _starting_agreement(calibration: BoardCalibration, image: np.ndarray) -> int:
    warped = calibration.warp(image)
    start = chess.Board()
    agreed = 0
    for square in chess.SQUARES:
        feature = square_feature(warped, square, calibration.warp_size)
        seen = calibration.occupancy_of(feature, square)
        if seen is None:
            continue
        if seen == (start.piece_at(square) is not None):
            agreed += 1
    return agreed


def draw_overlay(image: np.ndarray, calibration: BoardCalibration) -> np.ndarray:
    canvas = image.copy()
    inverse = np.linalg.inv(calibration.homography())
    for index in range(9):
        cell = (calibration.warp_size - 1) * index / 8
        horizontal = np.array([[[0, cell], [calibration.warp_size - 1, cell]]], dtype=np.float32)
        vertical = np.array([[[cell, 0], [cell, calibration.warp_size - 1]]], dtype=np.float32)
        for segment in (horizontal, vertical):
            mapped = cv2.perspectiveTransform(segment, inverse)[0]
            p1 = tuple(int(v) for v in mapped[0])
            p2 = tuple(int(v) for v in mapped[1])
            cv2.line(canvas, p1, p2, (40, 180, 255), 1, cv2.LINE_AA)
    for item in calibration.label_points():
        point = (int(item["x"]), int(item["y"]))
        name = str(item["square"])
        cv2.putText(canvas, name, (point[0] - 8, point[1] + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 0, 0), 2, cv2.LINE_AA)
        cv2.putText(canvas, name, (point[0] - 8, point[1] + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1, cv2.LINE_AA)
    return canvas


def skin_fraction(image: np.ndarray) -> float:
    if image.size == 0:
        return 0.0
    blue = image[:, :, 0].astype(np.int16)
    green = image[:, :, 1].astype(np.int16)
    red = image[:, :, 2].astype(np.int16)
    mask = (red > 180) & (green > 120) & (blue < 160) & (red > green + 20) & (red > blue + 25)
    return float(mask.mean())


def blur_variance(image: np.ndarray) -> float:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())

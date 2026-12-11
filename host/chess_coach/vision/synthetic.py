"""Drawn boards for tests and the laptop demo. These are not piece classifiers."""

from __future__ import annotations

import chess
import cv2
import numpy as np


LIGHT = (200, 225, 240)
DARK = (70, 100, 140)
WHITE_PIECE = (245, 245, 245)
BLACK_PIECE = (15, 15, 15)


def render_board(
    board: chess.Board,
    size: int = 400,
    hand: bool = False,
    blur: int = 0,
) -> np.ndarray:
    image = np.zeros((size, size, 3), dtype=np.uint8)
    cell = size // 8
    for square in chess.SQUARES:
        file = chess.square_file(square)
        rank = chess.square_rank(square)
        x0 = file * cell
        y0 = (7 - rank) * cell
        color = LIGHT if (file + rank) % 2 == 1 else DARK
        image[y0 : y0 + cell, x0 : x0 + cell] = color
        piece = board.piece_at(square)
        if piece is None:
            continue
        center = (x0 + cell // 2, y0 + cell // 2)
        paint = WHITE_PIECE if piece.color == chess.WHITE else BLACK_PIECE
        cv2.circle(image, center, max(6, cell // 3), paint, -1)
    if hand:
        cv2.ellipse(
            image,
            (size // 2, size // 2),
            (size // 3, size // 4),
            0,
            0,
            360,
            (140, 170, 230),
            -1,
        )
    if blur:
        kernel = blur if blur % 2 == 1 else blur + 1
        image = cv2.GaussianBlur(image, (kernel, kernel), 0)
    return image


def image_corners(size: int) -> list[tuple[float, float]]:
    edge = float(size - 1)
    return [(0.0, edge), (edge, edge), (edge, 0.0), (0.0, 0.0)]


def paste_on_canvas(board_image: np.ndarray, origin: tuple[int, int] = (40, 50)) -> tuple[np.ndarray, list[tuple[float, float]]]:
    board_h, board_w = board_image.shape[:2]
    canvas = np.zeros((board_h + 100, board_w + 80, 3), dtype=np.uint8)
    x, y = origin
    canvas[y : y + board_h, x : x + board_w] = board_image
    corners = [
        (float(x), float(y + board_h - 1)),
        (float(x + board_w - 1), float(y + board_h - 1)),
        (float(x + board_w - 1), float(y)),
        (float(x), float(y)),
    ]
    return canvas, corners

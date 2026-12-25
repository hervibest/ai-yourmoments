from typing import Literal

from bisect import bisect_right

SCORE_BOUNDS = (0.30, 0.32, 0.34, 0.36, 0.38, 0.40, 0.43, 0.46, 0.50)


def get_similarity_level(score: float) -> int | Literal[""]:
    return bisect_right(SCORE_BOUNDS, score) if score >= SCORE_BOUNDS[0] else ""


def build_match(match: dict) -> dict:
    return {
        key: match[key]
        for key in (
            "id",
            "photo_id",
            "user_id",
            "similarity",
            "created_at",
            "updated_at",
        )
    }


def build_photo_result(detail: dict, matches: list[dict]) -> dict:
    return {
        "photo_detail": {**detail, "type": "", "checksum": "", "width": 0, "height": 0},
        "user_similar_photo": [build_match(match) for match in matches],
    }


def build_bulk_result(batch_id: str, creator_id: str, photos: list[dict]) -> dict:
    flags = dict.fromkeys(("is_wishlist", "is_resend", "is_cart", "is_favorite"), False)
    return {
        "bulk_photo": {
            "id": batch_id,
            "creator_id": creator_id,
            "bulk_photo_status": "SUCCESS",
        },
        "bulk_user_similar_photo": [
            {
                "photo_detail": photo["photo_detail"],
                "user_similar_photo": [
                    {**match, **flags} for match in photo["user_similar_photo"]
                ],
            }
            for photo in photos
        ],
    }

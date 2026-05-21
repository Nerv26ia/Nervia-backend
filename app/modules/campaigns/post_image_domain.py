"""
Canonical string values for normalized per-post image state.

Use these in services when writing `post_image_candidates.source`,
`posts.image_generation_status`, and `posts.final_media_source`.
Legacy rows keep those columns NULL; JSON `extra_data` may still hold variants until migrated.
"""

# post_image_candidates.source
POST_IMAGE_CANDIDATE_SOURCE_AI = "ai_generated"
POST_IMAGE_CANDIDATE_SOURCE_UPLOADED = "uploaded"

# posts.image_generation_status (nullable = not tracked / legacy)
IMAGE_GENERATION_STATUS_IDLE = "idle"
IMAGE_GENERATION_STATUS_PENDING = "pending"
IMAGE_GENERATION_STATUS_READY = "ready"
IMAGE_GENERATION_STATUS_FAILED = "failed"

# posts.final_media_source (nullable = unknown / legacy text-only)
FINAL_MEDIA_SOURCE_NONE = "none"
FINAL_MEDIA_SOURCE_UPLOAD = "upload"
FINAL_MEDIA_SOURCE_AI = "ai_generated"

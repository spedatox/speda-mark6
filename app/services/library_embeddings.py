"""Use Iacon's local multilingual model for the Hall of Records."""

import numpy as np


def normalized(vector):
    values = np.asarray(vector, dtype=np.float32)
    if values.ndim != 1 or not values.size or not np.isfinite(values).all():
        raise ValueError("Library embedding is invalid")
    length = np.linalg.norm(values)
    if not length:
        raise ValueError("Library embedding is empty")
    return (values / length).tolist()


class LocalLibraryEmbedder:
    def __init__(self, model):
        self.model = model
        self.fingerprint = model.model_name

    async def embed(self, texts):
        return await self.model.embed_passages(texts)

    async def aclose(self):
        pass  # The local model is shared with Iacon.

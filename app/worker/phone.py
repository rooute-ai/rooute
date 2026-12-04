"""Client for the phone (MartiNPU) behind an OpenAI-style proxy. All model output is JSON validated by callers."""

from __future__ import annotations

import array
import os
from dataclasses import dataclass, field

import httpx


class PhoneError(RuntimeError):
    """The phone is unreachable or answered with something that is not the agreed shape."""


class PhoneRequestTooBig(PhoneError):
    """HTTP 400: the request was rejected (typically too long for the model context)."""


@dataclass
class Phone:
    url: str = ""
    key: str = ""
    summary_model: str = "lfm3-1.7b"
    embed_model: str = "embeddinggemma-300m"
    vision_model: str = "d1-3b"
    timeout_s: float = 180.0
    client: httpx.Client | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "Phone":
        return cls(
            url=os.environ.get("MARTINPU_URL", "").rstrip("/"),
            key=os.environ.get("MARTINPU_KEY", ""),
            summary_model=os.environ.get("SUMMARY_MODEL", "lfm3-1.7b"),
            embed_model=os.environ.get("EMBED_MODEL", "embeddinggemma-300m"),
            vision_model=os.environ.get("VISION_MODEL", "d1-3b"),
        )

    def _post(self, path: str, body: dict) -> dict:
        if not self.url:
            raise PhoneError("MARTINPU_URL is not set")
        client = self.client or httpx
        try:
            r = client.post(f"{self.url}{path}", json=body, timeout=self.timeout_s,
                            headers={"Authorization": f"Bearer {self.key}"})
            r.raise_for_status()
            data = r.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 400:
                raise PhoneRequestTooBig(f"{path}: HTTP 400") from exc
            raise PhoneError(f"{path}: {type(exc).__name__}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise PhoneError(f"{path}: {type(exc).__name__}") from exc  # never echo the URL or key
        if not isinstance(data, dict):
            raise PhoneError(f"{path}: unexpected response")
        return data

    def chat_json(self, body: dict) -> str:
        """POST /chat/completions, return the message content (a string the caller must parse and validate)."""
        data = self._post("/chat/completions", {"model": self.summary_model, **body})
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise PhoneError("/chat/completions: missing choices") from exc

    def embed(self, texts: list[str]) -> list[list[float]]:
        data = self._post("/embeddings", {"model": self.embed_model, "input": texts})
        try:
            rows = sorted(data["data"], key=lambda d: d["index"])
            vectors = [[float(x) for x in d["embedding"]] for d in rows]
        except (KeyError, TypeError, ValueError) as exc:
            raise PhoneError("/embeddings: bad shape") from exc
        if len(vectors) != len(texts) or not all(vectors):
            raise PhoneError("/embeddings: wrong number of vectors")
        return vectors

    def systemone(self, state: str, questions: dict, images: list[str] | None = None) -> dict:
        """POST /systemone (d1-3b typed questions); returns the `answers` object."""
        body: dict = {"model": self.vision_model, "state": state, "questions": questions}
        if images:
            body["images"] = images
        answers = self._post("/systemone", body).get("answers")
        if not isinstance(answers, dict):
            raise PhoneError("/systemone: missing answers")
        return answers


def to_blob(vector: list[float]) -> bytes:
    return array.array("f", vector).tobytes()


def from_blob(blob: bytes) -> array.array:
    a = array.array("f")
    a.frombytes(blob)
    return a

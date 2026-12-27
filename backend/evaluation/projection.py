from __future__ import annotations

import numpy as np
import torch
from torch import nn


class ResidualHead(nn.Module):
    """x + B(A(x)), L2-normalised, on frozen ResNet50 features.

    B starts at zero, so before training the head returns exactly the
    production embedding: training can only move away from the baseline if it
    helps on validation (early stopping), and the output keeps 2048 dimensions,
    so the pgvector column and HNSW index stay compatible.
    """

    def __init__(self, dim: int = 2048, rank: int = 256):
        super().__init__()
        self.down = nn.Linear(dim, rank, bias=False)
        self.up = nn.Linear(rank, dim, bias=False)
        nn.init.normal_(self.down.weight, std=dim ** -0.5)
        nn.init.zeros_(self.up.weight)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return nn.functional.normalize(x + self.up(self.down(x)), dim=-1)


def info_nce(anchor: torch.Tensor, positive: torch.Tensor, temperature: float) -> torch.Tensor:
    """Symmetric InfoNCE: each anchor must pick its own positive among the batch."""
    logits = anchor @ positive.T / temperature
    target = torch.arange(len(anchor))
    return 0.5 * (nn.functional.cross_entropy(logits, target) + nn.functional.cross_entropy(logits.T, target))


def project(head: nn.Module, vectors: np.ndarray) -> np.ndarray:
    head.eval()
    with torch.no_grad():
        return head(torch.from_numpy(vectors.astype(np.float32))).numpy()

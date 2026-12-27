# Entraînement de la tête résiduelle (20261227T182552Z)

Sources d'entraînement: 327 (split train + COCO supplémentaires, disjoints de val/test). Meilleure époque: 25. Durée: 113 s sur CPU.

| Modèle | Règle | Rappel test | FPR test | Rappel val |
|---|---|---|---|---|
| ResNet50 gelé (2048) | cosinus | 85.0% [82.7–87.0] | 2.4% [1.3–4.4] | 84.9% [82.7–86.9] |
| ResNet50 gelé (2048) | score fusionné calibré | 95.5% [94.1–96.6] | 2.7% [1.5–4.7] | 95.7% [94.4–96.8] |
| ResNet50 + tête résiduelle (rang 256) | cosinus | 86.2% [84.0–88.1] | 2.4% [1.3–4.4] | 87.1% [85.0–89.0] |
| ResNet50 + tête résiduelle (rang 256) | score fusionné calibré | 96.0% [94.6–97.0] | 2.4% [1.3–4.4] | 96.1% [94.8–97.1] |

Décision: refusé (gain de rappel val +0.4 points). La tête garde 2048 dimensions (colonne et index HNSW compatibles), mais les vecteurs changent : tout le registre devra être réencodé avant activation (migration à planifier).

![courbe](training_curve.png)

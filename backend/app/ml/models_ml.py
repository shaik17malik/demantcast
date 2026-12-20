from __future__ import annotations

from datetime import date, timedelta
import numpy as np
import pandas as pd
import shap
import torch
import torch.nn as nn
from xgboost import XGBRegressor

from app.ml.features import (
    FEATURE_COLUMNS,
    FEATURE_LABELS,
    build_future_step_features,
    build_training_matrix,
    extract_known_future_calendar,
    prepare_uncensored_series,
)
from app.ml.metrics import validate_forecast_quantiles


def _format_driver_list(
    feature_names: list[str],
    contributions: np.ndarray,
    top_k: int = 5,
) -> list[dict]:
    abs_vals = np.abs(contributions)
    total = float(np.sum(abs_vals)) or 1.0
    order = np.argsort(abs_vals)[::-1][:top_k]
    drivers: list[dict] = []
    for idx in order:
        feat = feature_names[int(idx)]
        val = float(contributions[int(idx)])
        pct = round((abs(val) / total) * 100.0, 1)
        direction = "positive" if val > 1e-4 else ("negative" if val < -1e-4 else "neutral")
        label = FEATURE_LABELS.get(feat, feat.replace("_", " ").title())
        desc = (
            f"Associated with {'higher' if direction == 'positive' else 'lower' if direction == 'negative' else 'neutral'} "
            f"predicted demand ({pct}% relative attribution; non-causal)."
        )
        drivers.append(
            {
                "feature": feat,
                "label": label,
                "importance": pct,
                "direction": direction,
                "description": desc,
            }
        )
    return drivers


class XGBoostQuantileModel:
    model_name = "xgboost"
    is_baseline = False
    explainability_method = "shap_tree"

    def __init__(self, n_estimators: int = 160, max_depth: int = 5, learning_rate: float = 0.06):
        self.n_estimators = n_estimators
        self.max_depth = max_depth
        self.learning_rate = learning_rate
        self.model_p10: XGBRegressor | None = None
        self.model_p50: XGBRegressor | None = None
        self.model_p90: XGBRegressor | None = None
        self.explainer: shap.TreeExplainer | None = None
        self.global_drivers: list[dict] = []
        self.series_state: dict[tuple[int, int], dict] = {}
        self.cat_map: dict[str, float] = {}
        self.cutoff_date: date | None = None

    def fit(self, sales_df: pd.DataFrame, cutoff_date: date) -> "XGBoostQuantileModel":
        self.cutoff_date = cutoff_date
        hist = sales_df[sales_df["sale_date"] <= cutoff_date].copy()
        if hist.empty:
            return self

        cleaned = prepare_uncensored_series(hist)
        categories = sorted(cleaned["category"].astype(str).unique().tolist())
        self.cat_map = {c: float(i) for i, c in enumerate(categories)}

        self.series_state = {}
        for (sku_id, wh_id), grp in cleaned.groupby(["sku_id", "warehouse_id"], sort=False):
            g = grp.sort_values("sale_date").reset_index(drop=True)
            sigs = g["demand_signal"].tolist()
            last_row = g.iloc[-1]
            comp = last_row.get("competitor_price")
            up = last_row.get("unit_price")
            price_ratio = (
                float(up) / float(comp)
                if pd.notna(up) and pd.notna(comp) and float(comp) > 0
                else 1.0
            )
            self.series_state[(int(sku_id), int(wh_id))] = {
                "signals": sigs,
                "category_code": self.cat_map.get(str(last_row["category"]), 0.0),
                "recent_stockout_rate": float(g["is_stockout_constrained"].tail(7).mean()),
                "recent_missing_rate": float(g["is_missing"].tail(7).mean()),
                "cutoff_price_ratio": price_ratio,
                "cutoff_web_trend": (
                    float(last_row["web_trend_index"])
                    if pd.notna(last_row.get("web_trend_index"))
                    else 50.0
                ),
                "cutoff_macro_index": (
                    float(last_row["macro_index"])
                    if pd.notna(last_row.get("macro_index"))
                    else 100.0
                ),
            }

        X, y = build_training_matrix(sales_df, cutoff_date)
        if len(X) < 10:
            self.model_p50 = None
            return self

        common_params = dict(
            n_estimators=self.n_estimators,
            max_depth=self.max_depth,
            learning_rate=self.learning_rate,
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=42,
            n_jobs=2,
        )
        self.model_p10 = XGBRegressor(objective="reg:quantileerror", quantile_alpha=0.1, **common_params)
        self.model_p50 = XGBRegressor(objective="reg:quantileerror", quantile_alpha=0.5, **common_params)
        self.model_p90 = XGBRegressor(objective="reg:quantileerror", quantile_alpha=0.9, **common_params)

        self.model_p10.fit(X, y)
        self.model_p50.fit(X, y)
        self.model_p90.fit(X, y)

        self.explainer = shap.TreeExplainer(self.model_p50)
        sample_X = X.tail(min(300, len(X)))
        shap_vals = self.explainer.shap_values(sample_X)
        mean_abs = np.mean(np.abs(shap_vals), axis=0)
        self.global_drivers = _format_driver_list(FEATURE_COLUMNS, mean_abs, top_k=6)
        return self

    def predict(
        self,
        series_keys: list[tuple[int, int]],
        cutoff_date: date,
        horizon_days: int,
        sales_df: pd.DataFrame | None = None,
    ) -> list[dict]:
        rows: list[dict] = []
        for sku_id, wh_id in series_keys:
            state = self.series_state.get((sku_id, wh_id))
            if state is None or self.model_p50 is None or self.model_p10 is None or self.model_p90 is None:
                hist = state["signals"] if state else []
                for step in range(1, horizon_days + 1):
                    f_date = cutoff_date + timedelta(days=step)
                    pt = round(max(0.0, float(np.mean(hist[-7:]))) if hist else 0.0, 2)
                    validate_forecast_quantiles(pt)
                    rows.append(
                        {
                            "sku_id": sku_id,
                            "warehouse_id": wh_id,
                            "forecast_date": f_date,
                            "horizon_step": step,
                            "point_forecast": pt,
                            "p10": None,
                            "p50": None,
                            "p90": None,
                            "has_uncertainty": False,
                            "drivers": self.global_drivers[:5],
                        }
                    )
                continue

            schedule = (
                extract_known_future_calendar(sales_df, sku_id, wh_id, cutoff_date, horizon_days)
                if sales_df is not None
                else {}
            )
            rolling_hist = list(state["signals"])
            step_features: list[dict[str, float]] = []
            step_preds: list[tuple[date, int, float, float, float]] = []

            for step in range(1, horizon_days + 1):
                f_date = cutoff_date + timedelta(days=step)
                promo, disc, holiday = schedule.get(f_date, (False, 0.0, False))
                feat_dict = build_future_step_features(
                    history_signals=rolling_hist,
                    recent_stockout_rate=state["recent_stockout_rate"],
                    recent_missing_rate=state["recent_missing_rate"],
                    sku_id=sku_id,
                    warehouse_id=wh_id,
                    category_code=state["category_code"],
                    target_date=f_date,
                    known_promo=promo,
                    known_discount=disc,
                    known_holiday=holiday,
                    cutoff_price_ratio=state["cutoff_price_ratio"],
                    cutoff_web_trend=state["cutoff_web_trend"],
                    cutoff_macro_index=state["cutoff_macro_index"],
                )
                X_step = pd.DataFrame([feat_dict], columns=FEATURE_COLUMNS)
                raw_p10 = max(0.0, float(self.model_p10.predict(X_step)[0]))
                raw_p50 = max(0.0, float(self.model_p50.predict(X_step)[0]))
                raw_p90 = max(0.0, float(self.model_p90.predict(X_step)[0]))
                # Guarantee quantile monotonicity
                q10, q50, q90 = sorted([raw_p10, raw_p50, raw_p90])
                q10, q50, q90 = round(q10, 2), round(q50, 2), round(q90, 2)
                validate_forecast_quantiles(q50, q10, q50, q90)

                rolling_hist.append(q50)
                step_features.append(feat_dict)
                step_preds.append((f_date, step, q10, q50, q90))

            # Compute local SHAP attribution across the horizon for this SKU-warehouse
            series_drivers = self.global_drivers[:5]
            if self.explainer is not None and step_features:
                X_horizon = pd.DataFrame(step_features, columns=FEATURE_COLUMNS)
                sv = self.explainer.shap_values(X_horizon)
                mean_sv = np.mean(sv, axis=0)
                series_drivers = _format_driver_list(FEATURE_COLUMNS, mean_sv, top_k=5)

            for f_date, step, q10, q50, q90 in step_preds:
                rows.append(
                    {
                        "sku_id": sku_id,
                        "warehouse_id": wh_id,
                        "forecast_date": f_date,
                        "horizon_step": step,
                        "point_forecast": q50,
                        "p10": q10,
                        "p50": q50,
                        "p90": q90,
                        "has_uncertainty": True,
                        "drivers": series_drivers,
                    }
                )
        return rows


class _DemandLSTMNet(nn.Module):
    def __init__(self, n_features: int, hidden_size: int = 48):
        super().__init__()
        self.lstm = nn.LSTM(
            input_size=n_features,
            hidden_size=hidden_size,
            num_layers=2,
            batch_first=True,
            dropout=0.1,
        )
        self.head = nn.Sequential(
            nn.Linear(hidden_size, 32),
            nn.ReLU(),
            nn.Linear(32, 3),  # P10, P50, P90
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out, _ = self.lstm(x)
        last = out[:, -1, :]
        return torch.nn.functional.softplus(self.head(last))


def _pinball_loss(preds: torch.Tensor, target: torch.Tensor, quantiles=(0.1, 0.5, 0.9)) -> torch.Tensor:
    losses = []
    for i, q in enumerate(quantiles):
        err = target - preds[:, i]
        losses.append(torch.maximum(q * err, (q - 1.0) * err))
    return torch.mean(torch.stack(losses, dim=1))


class LSTMForecasterModel:
    model_name = "lstm"
    is_baseline = False
    explainability_method = "gradient_saliency"

    def __init__(self, seq_len: int = 14, epochs: int = 12, lr: float = 3e-3):
        self.seq_len = seq_len
        self.epochs = epochs
        self.lr = lr
        self.net: _DemandLSTMNet | None = None
        self.feat_mean: np.ndarray | None = None
        self.feat_std: np.ndarray | None = None
        self.series_state: dict[tuple[int, int], dict] = {}
        self.cat_map: dict[str, float] = {}
        self.global_drivers: list[dict] = []
        self.cutoff_date: date | None = None

    def fit(self, sales_df: pd.DataFrame, cutoff_date: date) -> "LSTMForecasterModel":
        torch.manual_seed(42)
        np.random.seed(42)
        self.cutoff_date = cutoff_date
        hist = sales_df[sales_df["sale_date"] <= cutoff_date].copy()
        if hist.empty:
            return self

        cleaned = prepare_uncensored_series(hist)
        categories = sorted(cleaned["category"].astype(str).unique().tolist())
        self.cat_map = {c: float(i) for i, c in enumerate(categories)}

        # Build sequential windows per series
        X_all, y_all = build_training_matrix(sales_df, cutoff_date)
        if len(X_all) < self.seq_len + 10:
            self.net = None
            return self

        # Group sequences cleanly by (sku_id, warehouse_id)
        X_np = X_all[FEATURE_COLUMNS].to_numpy(dtype=np.float32)
        y_np = y_all.to_numpy(dtype=np.float32)
        self.feat_mean = X_np.mean(axis=0)
        self.feat_std = np.where(X_np.std(axis=0) < 1e-5, 1.0, X_np.std(axis=0))
        X_norm = (X_np - self.feat_mean) / self.feat_std

        seqs = []
        targs = []
        # Map sequences by series_id pairs inside X_all
        sku_col = X_all["sku_id"].to_numpy()
        wh_col = X_all["warehouse_id"].to_numpy()
        pair_ids = list(zip(sku_col, wh_col))
        unique_pairs = list(dict.fromkeys(pair_ids))

        for s_id, w_id in unique_pairs:
            mask = (sku_col == s_id) & (wh_col == w_id)
            x_s = X_norm[mask]
            y_s = y_np[mask]
            if len(x_s) <= self.seq_len:
                continue
            for i in range(self.seq_len, len(x_s)):
                seqs.append(x_s[i - self.seq_len : i])
                targs.append(y_s[i])

        if not seqs:
            self.net = None
            return self

        X_tensor = torch.tensor(np.asarray(seqs, dtype=np.float32))
        y_tensor = torch.tensor(np.asarray(targs, dtype=np.float32))

        self.net = _DemandLSTMNet(n_features=len(FEATURE_COLUMNS), hidden_size=48)
        optimizer = torch.optim.Adam(self.net.parameters(), lr=self.lr)

        dataset = torch.utils.data.TensorDataset(X_tensor, y_tensor)
        loader = torch.utils.data.DataLoader(dataset, batch_size=128, shuffle=True)

        self.net.train()
        for _ in range(self.epochs):
            for bx, by in loader:
                optimizer.zero_grad()
                preds = self.net(bx)
                loss = _pinball_loss(preds, by)
                loss.backward()
                optimizer.step()

        self.net.eval()

        # Store latest sequence state per series for recursive forecasting
        self.series_state = {}
        for (sku_id, wh_id), grp in cleaned.groupby(["sku_id", "warehouse_id"], sort=False):
            g = grp.sort_values("sale_date").reset_index(drop=True)
            sigs = g["demand_signal"].tolist()
            last_row = g.iloc[-1]
            comp = last_row.get("competitor_price")
            up = last_row.get("unit_price")
            price_ratio = (
                float(up) / float(comp)
                if pd.notna(up) and pd.notna(comp) and float(comp) > 0
                else 1.0
            )
            mask = (sku_col == float(sku_id)) & (wh_col == float(wh_id))
            hist_feats = X_np[mask][-self.seq_len :]
            self.series_state[(int(sku_id), int(wh_id))] = {
                "signals": sigs,
                "hist_feats": hist_feats,
                "category_code": self.cat_map.get(str(last_row["category"]), 0.0),
                "recent_stockout_rate": float(g["is_stockout_constrained"].tail(7).mean()),
                "recent_missing_rate": float(g["is_missing"].tail(7).mean()),
                "cutoff_price_ratio": price_ratio,
                "cutoff_web_trend": (
                    float(last_row["web_trend_index"])
                    if pd.notna(last_row.get("web_trend_index"))
                    else 50.0
                ),
                "cutoff_macro_index": (
                    float(last_row["macro_index"])
                    if pd.notna(last_row.get("macro_index"))
                    else 100.0
                ),
            }

        # Gradient saliency attribution for global explainability
        sample_x = X_tensor[: min(64, len(X_tensor))].clone().detach().requires_grad_(True)
        out = self.net(sample_x)[:, 1].sum()
        out.backward()
        saliency = sample_x.grad.abs().mean(dim=(0, 1)).detach().numpy()
        self.global_drivers = _format_driver_list(FEATURE_COLUMNS, saliency, top_k=6)
        return self

    def predict(
        self,
        series_keys: list[tuple[int, int]],
        cutoff_date: date,
        horizon_days: int,
        sales_df: pd.DataFrame | None = None,
    ) -> list[dict]:
        rows: list[dict] = []
        for sku_id, wh_id in series_keys:
            state = self.series_state.get((sku_id, wh_id))
            if (
                state is None
                or self.net is None
                or self.feat_mean is None
                or self.feat_std is None
                or len(state["hist_feats"]) < self.seq_len
            ):
                hist = state["signals"] if state else []
                for step in range(1, horizon_days + 1):
                    f_date = cutoff_date + timedelta(days=step)
                    pt = round(max(0.0, float(np.mean(hist[-7:]))) if hist else 0.0, 2)
                    validate_forecast_quantiles(pt)
                    rows.append(
                        {
                            "sku_id": sku_id,
                            "warehouse_id": wh_id,
                            "forecast_date": f_date,
                            "horizon_step": step,
                            "point_forecast": pt,
                            "p10": None,
                            "p50": None,
                            "p90": None,
                            "has_uncertainty": False,
                            "drivers": self.global_drivers[:5],
                        }
                    )
                continue

            schedule = (
                extract_known_future_calendar(sales_df, sku_id, wh_id, cutoff_date, horizon_days)
                if sales_df is not None
                else {}
            )
            rolling_hist = list(state["signals"])
            seq_raw = list(state["hist_feats"])

            for step in range(1, horizon_days + 1):
                f_date = cutoff_date + timedelta(days=step)
                promo, disc, holiday = schedule.get(f_date, (False, 0.0, False))
                feat_dict = build_future_step_features(
                    history_signals=rolling_hist,
                    recent_stockout_rate=state["recent_stockout_rate"],
                    recent_missing_rate=state["recent_missing_rate"],
                    sku_id=sku_id,
                    warehouse_id=wh_id,
                    category_code=state["category_code"],
                    target_date=f_date,
                    known_promo=promo,
                    known_discount=disc,
                    known_holiday=holiday,
                    cutoff_price_ratio=state["cutoff_price_ratio"],
                    cutoff_web_trend=state["cutoff_web_trend"],
                    cutoff_macro_index=state["cutoff_macro_index"],
                )
                row_vec = np.asarray([feat_dict[c] for c in FEATURE_COLUMNS], dtype=np.float32)
                seq_raw.append(row_vec)
                window = np.asarray(seq_raw[-self.seq_len :], dtype=np.float32)
                norm_win = (window - self.feat_mean) / self.feat_std
                with torch.no_grad():
                    preds = self.net(torch.tensor(norm_win).unsqueeze(0)).squeeze(0).numpy()
                q10, q50, q90 = sorted([max(0.0, float(preds[0])), max(0.0, float(preds[1])), max(0.0, float(preds[2]))])
                q10, q50, q90 = round(q10, 2), round(q50, 2), round(q90, 2)
                validate_forecast_quantiles(q50, q10, q50, q90)
                rolling_hist.append(q50)
                rows.append(
                    {
                        "sku_id": sku_id,
                        "warehouse_id": wh_id,
                        "forecast_date": f_date,
                        "horizon_step": step,
                        "point_forecast": q50,
                        "p10": q10,
                        "p50": q50,
                        "p90": q90,
                        "has_uncertainty": True,
                        "drivers": self.global_drivers[:5],
                    }
                )
        return rows

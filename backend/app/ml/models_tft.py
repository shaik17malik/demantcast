from __future__ import annotations

import logging
import warnings
from datetime import date, timedelta
import numpy as np
import pandas as pd
import torch
import lightning.pytorch as pl
from pytorch_forecasting import TemporalFusionTransformer, TimeSeriesDataSet
from pytorch_forecasting.data import GroupNormalizer
from pytorch_forecasting.metrics import QuantileLoss

from app.ml.features import (
    FEATURE_LABELS,
    extract_known_future_calendar,
    prepare_uncensored_series,
)
from app.ml.metrics import validate_forecast_quantiles

logger = logging.getLogger(__name__)


class TFTForecasterModel:
    """Temporal Fusion Transformer (PyTorch Forecasting) with quantile outputs and interpretation."""

    model_name = "tft"
    is_baseline = False
    explainability_method = "tft_attention"

    def __init__(
        self,
        max_encoder_length: int = 28,
        max_prediction_length: int = 28,
        max_epochs: int = 4,
        hidden_size: int = 16,
    ):
        self.max_encoder_length = max_encoder_length
        self.max_prediction_length = max_prediction_length
        self.max_epochs = max_epochs
        self.hidden_size = hidden_size
        self.training_dataset: TimeSeriesDataSet | None = None
        self.tft: TemporalFusionTransformer | None = None
        self.hist_panel: pd.DataFrame | None = None
        self.global_drivers: list[dict] = []
        self.cutoff_date: date | None = None
        self.min_date: date | None = None

    def _build_panel(self, sales_df: pd.DataFrame, cutoff_date: date) -> pd.DataFrame:
        hist = sales_df[sales_df["sale_date"] <= cutoff_date].copy()
        cleaned = prepare_uncensored_series(hist)
        cleaned["sale_date"] = pd.to_datetime(cleaned["sale_date"]).dt.date
        self.min_date = min(cleaned["sale_date"])
        cleaned["time_idx"] = cleaned["sale_date"].apply(lambda d: (d - self.min_date).days)
        cleaned["series_id"] = (
            cleaned["sku_id"].astype(str) + "_" + cleaned["warehouse_id"].astype(str)
        )
        cleaned["sku_str"] = cleaned["sku_id"].astype(str)
        cleaned["wh_str"] = cleaned["warehouse_id"].astype(str)
        cleaned["category"] = cleaned["category"].astype(str)
        cleaned["dow"] = cleaned["sale_date"].apply(lambda d: str(d.weekday()))
        cleaned["promo_num"] = cleaned["promo_flag"].astype(float)
        cleaned["holiday_num"] = cleaned["holiday_flag"].astype(float)
        cleaned["discount_pct"] = cleaned["discount_pct"].fillna(0.0).astype(float)
        cleaned["web_trend_index"] = cleaned["web_trend_index"].fillna(50.0).astype(float)
        cleaned["macro_index"] = cleaned["macro_index"].fillna(100.0).astype(float)
        cleaned["competitor_price"] = (
            cleaned["competitor_price"]
            .fillna(cleaned["unit_price"])
            .fillna(10.0)
            .astype(float)
        )
        cleaned["demand_signal"] = cleaned["demand_signal"].clip(lower=0.0).astype(float)
        return cleaned.sort_values(["series_id", "time_idx"]).reset_index(drop=True)

    def fit(self, sales_df: pd.DataFrame, cutoff_date: date) -> "TFTForecasterModel":
        pl.seed_everything(42, workers=False)
        self.cutoff_date = cutoff_date
        panel = self._build_panel(sales_df, cutoff_date)
        self.hist_panel = panel

        max_time_idx = int(panel["time_idx"].max())
        # Ensure we have enough history for encoder + prediction window
        min_series_len = int(panel.groupby("series_id")["time_idx"].count().min())
        enc_len = min(self.max_encoder_length, max(14, min_series_len - self.max_prediction_length - 2))
        if enc_len < 7 or max_time_idx < enc_len + self.max_prediction_length:
            raise ValueError(
                f"Insufficient history for TFT (min_series_len={min_series_len}, max_time_idx={max_time_idx})"
            )

        self.max_encoder_length = enc_len
        training_cutoff = max_time_idx - self.max_prediction_length

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.training_dataset = TimeSeriesDataSet(
                panel[panel["time_idx"] <= training_cutoff],
                time_idx="time_idx",
                target="demand_signal",
                group_ids=["series_id"],
                min_encoder_length=max(7, enc_len // 2),
                max_encoder_length=enc_len,
                min_prediction_length=1,
                max_prediction_length=self.max_prediction_length,
                static_categoricals=["sku_str", "wh_str", "category"],
                time_varying_known_categoricals=["dow"],
                time_varying_known_reals=["time_idx", "promo_num", "discount_pct", "holiday_num"],
                time_varying_unknown_reals=[
                    "demand_signal",
                    "competitor_price",
                    "web_trend_index",
                    "macro_index",
                ],
                target_normalizer=GroupNormalizer(groups=["series_id"], transformation="softplus"),
                add_relative_time_idx=True,
                add_target_scales=True,
                add_encoder_length=True,
                allow_missing_timesteps=True,
            )

            validation = TimeSeriesDataSet.from_dataset(
                self.training_dataset, panel, predict=True, stop_randomization=True
            )
            train_loader = self.training_dataset.to_dataloader(
                train=True, batch_size=64, num_workers=0
            )
            val_loader = validation.to_dataloader(
                train=False, batch_size=64, num_workers=0
            )

            self.tft = TemporalFusionTransformer.from_dataset(
                self.training_dataset,
                learning_rate=0.02,
                hidden_size=self.hidden_size,
                attention_head_size=2,
                dropout=0.15,
                hidden_continuous_size=8,
                loss=QuantileLoss(quantiles=[0.1, 0.5, 0.9]),
                log_interval=-1,
                reduce_on_plateau_patience=3,
            )

            trainer = pl.Trainer(
                max_epochs=self.max_epochs,
                accelerator="cpu",
                devices=1,
                enable_model_summary=False,
                enable_checkpointing=False,
                logger=False,
                gradient_clip_val=0.2,
            )
            trainer.fit(self.tft, train_dataloaders=train_loader, val_dataloaders=val_loader)
            self.tft.eval()

            # Extract TFT variable selection weights as genuine model interpretation
            raw_pred = self.tft.predict(val_loader, mode="raw", return_x=False)
            interp = self.tft.interpret_output(raw_pred, reduction="sum")
            self.global_drivers = self._extract_tft_drivers(interp)
        return self

    def _extract_tft_drivers(self, interp: dict) -> list[dict]:
        friendly = {
            "promo_num": ("Active Promotion", "promo_flag"),
            "discount_pct": ("Promotional Discount %", "discount_pct"),
            "holiday_num": ("Holiday Calendar", "holiday_flag"),
            "dow": ("Day of Week", "day_of_week"),
            "demand_signal": ("Historical Demand Trajectory", "lag_1"),
            "competitor_price": ("Competitor Pricing", "price_ratio"),
            "web_trend_index": ("Web Search Interest", "web_trend_index"),
            "macro_index": ("Macro Retail Index", "macro_index"),
            "relative_time_idx": ("Forecast Horizon Position", "horizon"),
            "encoder_length": ("History Window Length", "history"),
            "demand_signal_center": ("Series Baseline Level", "roll_mean_28"),
            "demand_signal_scale": ("Series Demand Scale", "roll_std_7"),
            "sku_str": ("SKU Identity", "sku_id"),
            "wh_str": ("Warehouse Location", "warehouse_id"),
            "category": ("Product Category", "category_code"),
        }
        scores: dict[str, float] = {}
        if self.tft is not None:
            for key, names in [
                ("encoder_variables", self.tft.encoder_variables),
                ("decoder_variables", self.tft.decoder_variables),
                ("static_variables", self.tft.static_variables),
            ]:
                if key in interp and interp[key] is not None:
                    vals = interp[key].detach().cpu().numpy().tolist()
                    for n, v in zip(names, vals):
                        scores[n] = scores.get(n, 0.0) + abs(float(v))

        total = sum(scores.values()) or 1.0
        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:6]
        drivers: list[dict] = []
        for raw_name, val in ranked:
            label, feat_key = friendly.get(
                raw_name, (FEATURE_LABELS.get(raw_name, raw_name), raw_name)
            )
            pct = round((val / total) * 100.0, 1)
            drivers.append(
                {
                    "feature": feat_key,
                    "label": label,
                    "importance": pct,
                    "direction": "neutral",
                    "description": (
                        f"TFT variable selection weight ({pct}% relative attention share; non-causal)."
                    ),
                }
            )
        return drivers

    def predict(
        self,
        series_keys: list[tuple[int, int]],
        cutoff_date: date,
        horizon_days: int,
        sales_df: pd.DataFrame | None = None,
    ) -> list[dict]:
        if (
            self.tft is None
            or self.training_dataset is None
            or self.hist_panel is None
            or self.min_date is None
        ):
            raise RuntimeError("TFT model is not fitted.")

        # Build encoder + decoder dataframe strictly using historical panel <= cutoff_date
        # plus known future calendar/promo/holiday schedule (zero leakage of future targets or unknown inputs)
        cutoff_panel = self.hist_panel[self.hist_panel["sale_date"] <= cutoff_date].copy()
        if cutoff_panel.empty:
            raise ValueError("No historical rows available at cutoff_date for TFT prediction.")

        # Recompute panel if sales_df passed with newer history up to cutoff_date
        if sales_df is not None:
            new_hist = sales_df[sales_df["sale_date"] <= cutoff_date]
            if not new_hist.empty and new_hist["sale_date"].max() > cutoff_panel["sale_date"].max():
                cutoff_panel = self._build_panel(new_hist, cutoff_date)

        last_time_idx = int((cutoff_date - self.min_date).days)
        pred_len = min(horizon_days, self.max_prediction_length)

        future_rows = []
        valid_series: set[str] = set()
        for sku_id, wh_id in series_keys:
            sid = f"{sku_id}_{wh_id}"
            s_hist = cutoff_panel[cutoff_panel["series_id"] == sid]
            if s_hist.empty:
                continue
            valid_series.add(sid)
            last_rec = s_hist.iloc[-1]
            schedule = (
                extract_known_future_calendar(sales_df, sku_id, wh_id, cutoff_date, pred_len)
                if sales_df is not None
                else {}
            )
            for step in range(1, self.max_prediction_length + 1):
                f_date = cutoff_date + timedelta(days=step)
                promo, disc, holiday = schedule.get(f_date, (False, 0.0, False))
                future_rows.append(
                    {
                        "sku_id": sku_id,
                        "warehouse_id": wh_id,
                        "sale_date": f_date,
                        "time_idx": last_time_idx + step,
                        "series_id": sid,
                        "sku_str": str(sku_id),
                        "wh_str": str(wh_id),
                        "category": str(last_rec["category"]),
                        "dow": str(f_date.weekday()),
                        "promo_num": 1.0 if promo else 0.0,
                        "discount_pct": float(disc),
                        "holiday_num": 1.0 if holiday else 0.0,
                        # Unknown future covariates frozen at cutoff values (zero leakage)
                        "demand_signal": float(last_rec["demand_signal"]),
                        "competitor_price": float(last_rec["competitor_price"]),
                        "web_trend_index": float(last_rec["web_trend_index"]),
                        "macro_index": float(last_rec["macro_index"]),
                    }
                )

        enc_cutoff = last_time_idx - self.max_encoder_length - 2
        enc_df = cutoff_panel[
            (cutoff_panel["series_id"].isin(valid_series))
            & (cutoff_panel["time_idx"] >= enc_cutoff)
        ][
            [
                "sku_id",
                "warehouse_id",
                "sale_date",
                "time_idx",
                "series_id",
                "sku_str",
                "wh_str",
                "category",
                "dow",
                "promo_num",
                "discount_pct",
                "holiday_num",
                "demand_signal",
                "competitor_price",
                "web_trend_index",
                "macro_index",
            ]
        ]
        dec_df = pd.DataFrame(future_rows)
        pred_input = pd.concat([enc_df, dec_df], ignore_index=True).sort_values(
            ["series_id", "time_idx"]
        )

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pred_ds = TimeSeriesDataSet.from_dataset(
                self.training_dataset,
                pred_input,
                predict=True,
                stop_randomization=True,
            )
            pred_loader = pred_ds.to_dataloader(train=False, batch_size=64, num_workers=0)
            res = self.tft.predict(pred_loader, mode="quantiles", return_index=True)
            quantiles_tensor = res.output  # shape: (n_series, max_prediction_length, 3)
            index_df = res.index

        # Map predicted tensors back to series_id
        pred_map: dict[str, np.ndarray] = {}
        q_np = quantiles_tensor.detach().cpu().numpy()
        for idx_row, sid in enumerate(index_df["series_id"].tolist()):
            pred_map[str(sid)] = q_np[idx_row]

        rows: list[dict] = []
        for sku_id, wh_id in series_keys:
            sid = f"{sku_id}_{wh_id}"
            q_arr = pred_map.get(sid)
            for step in range(1, horizon_days + 1):
                f_date = cutoff_date + timedelta(days=step)
                if q_arr is not None and step - 1 < len(q_arr):
                    raw10, raw50, raw90 = q_arr[step - 1]
                    q10, q50, q90 = sorted(
                        [max(0.0, float(raw10)), max(0.0, float(raw50)), max(0.0, float(raw90))]
                    )
                    q10, q50, q90 = round(q10, 2), round(q50, 2), round(q90, 2)
                    validate_forecast_quantiles(q50, q10, q50, q90)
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
                else:
                    validate_forecast_quantiles(0.0)
                    rows.append(
                        {
                            "sku_id": sku_id,
                            "warehouse_id": wh_id,
                            "forecast_date": f_date,
                            "horizon_step": step,
                            "point_forecast": 0.0,
                            "p10": None,
                            "p50": None,
                            "p90": None,
                            "has_uncertainty": False,
                            "drivers": self.global_drivers[:5],
                        }
                    )
        return rows

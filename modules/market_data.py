# -*- coding: utf-8 -*-
"""
KRX 시장 데이터 조회 모듈 (pykrx 사용, API 키 불필요)
- 최근 영업일의 종가/시가총액/PER/PBR/BPS/EPS
- 최근 N일 수익률로 베타(시장민감도) 계산

[수정 사항]
- KRX 서버가 클라우드(해외 리전) IP의 반복 요청을 레이트리밋/차단하는
  경우가 있어, 호출 간 지연 + 재시도(backoff)를 추가.
- 기존에는 '시세(OHLCV)'만 있으면 최근 거래일로 판단했으나, 시세와
  시가총액 집계 시점이 어긋나는 경우가 있어 '시세와 시가총액이 둘 다
  존재하는 날짜'를 최근 거래일로 판단하도록 변경.
"""
import time
from datetime import datetime, timedelta

import pandas as pd
from pykrx import stock

KOSPI_INDEX_CODE = "1001"
KOSDAQ_INDEX_CODE = "2001"

_REQUEST_DELAY_SEC = 0.6
_MAX_RETRIES = 3


def _fmt(d: datetime) -> str:
    return d.strftime("%Y%m%d")


def _safe_call(func, *args, **kwargs):
    """pykrx 호출을 재시도와 함께 감싸는 헬퍼."""
    last_df = None
    for attempt in range(_MAX_RETRIES):
        try:
            df = func(*args, **kwargs)
            last_df = df
            if df is not None and not df.empty:
                return df
        except Exception:
            last_df = None
        time.sleep(_REQUEST_DELAY_SEC * (attempt + 1))
    return last_df if last_df is not None else pd.DataFrame()


def get_latest_trading_date(ticker: str, lookback_days: int = 15) -> str:
    """OHLCV와 시가총액 데이터가 '둘 다' 존재하는 가장 최근 영업일을 YYYYMMDD로 반환."""
    today = datetime.now()
    for i in range(lookback_days):
        d = today - timedelta(days=i)
        ds = _fmt(d)
        ohlcv = _safe_call(stock.get_market_ohlcv_by_date, ds, ds, ticker)
        if ohlcv is None or ohlcv.empty:
            continue
        cap = _safe_call(stock.get_market_cap_by_date, ds, ds, ticker)
        if cap is not None and not cap.empty:
            return ds
    raise RuntimeError("최근 거래일 데이터를 찾을 수 없습니다. (상장폐지/코드 오류/KRX 응답 지연 가능)")


def get_market_snapshot(ticker: str) -> dict:
    """현재가, 시가총액, 상장주식수, PER, PBR, EPS, BPS 스냅샷."""
    date = get_latest_trading_date(ticker)

    ohlcv = _safe_call(stock.get_market_ohlcv_by_date, date, date, ticker)
    cap = _safe_call(stock.get_market_cap_by_date, date, date, ticker)
    fund = _safe_call(stock.get_market_fundamental_by_date, date, date, ticker)

    if ohlcv.empty or cap.empty:
        raise RuntimeError(
            f"시세/시가총액 데이터를 가져오지 못했습니다. (조회일: {date}, "
            f"KRX 서버 응답 지연/차단 가능성 - 잠시 후 다시 시도해주세요)"
        )

    close_price = int(ohlcv["종가"].iloc[0])
    market_cap = int(cap["시가총액"].iloc[0])
    shares_outstanding = int(cap["상장주식수"].iloc[0])

    per = pbr = eps = bps = None
    if not fund.empty:
        row = fund.iloc[0]
        per = float(row.get("PER")) if pd.notna(row.get("PER")) else None
        pbr = float(row.get("PBR")) if pd.notna(row.get("PBR")) else None
        eps = float(row.get("EPS")) if pd.notna(row.get("EPS")) else None
        bps = float(row.get("BPS")) if pd.notna(row.get("BPS")) else None

    return {
        "as_of": date,
        "close_price": close_price,
        "market_cap": market_cap,
        "shares_outstanding": shares_outstanding,
        "per_market": per,
        "pbr_market": pbr,
        "eps_market": eps,
        "bps_market": bps,
    }


def estimate_beta(ticker: str, years: int = 3, index_code: str = KOSPI_INDEX_CODE) -> float | None:
    """최근 N년 일간 수익률로 시장(코스피) 대비 베타를 추정 (단순 회귀 기울기).
    데이터가 부족하면 None 반환.
    """
    end = datetime.now()
    start = end - timedelta(days=365 * years + 10)

    stock_px = _safe_call(stock.get_market_ohlcv_by_date, _fmt(start), _fmt(end), ticker)
    index_px = _safe_call(stock.get_index_ohlcv_by_date, _fmt(start), _fmt(end), index_code)

    if stock_px.empty or index_px.empty:
        return None

    s_ret = stock_px["종가"].pct_change().dropna()
    i_ret = index_px["종가"].pct_change().dropna()

    merged = pd.concat([s_ret, i_ret], axis=1, join="inner")
    merged.columns = ["stock", "index"]
    merged = merged.dropna()

    if len(merged) < 60:  # 최소 표본 확보 안되면 신뢰 불가
        return None

    covariance = merged["stock"].cov(merged["index"])
    variance = merged["index"].var()
    if variance == 0:
        return None
    return float(covariance / variance)

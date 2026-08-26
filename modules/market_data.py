# -*- coding: utf-8 -*-
"""
네이버 금융 크롤링 기반 시장 데이터 조회 모듈 (API 키 불필요)
- pykrx가 Streamlit Cloud 등 해외 리전에서 KRX 서버에 차단/레이트리밋 당하는
  문제를 우회하기 위해 네이버 금융 페이지 크롤링으로 대체.
- 현재가/시가총액/PER/PBR/EPS/BPS 스냅샷
- 최근 N년 일별 시세로 베타(시장민감도) 계산

주의: 네이버 금융의 HTML 구조는 예고 없이 바뀔 수 있습니다.
      값이 계속 비어 나오면 _debug_dump() 로 원본 HTML을 확인해보세요.
"""
import ast
import re
import time
from datetime import datetime, timedelta

import pandas as pd
import requests
from bs4 import BeautifulSoup

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}

_MAIN_URL = "https://finance.naver.com/item/main.naver"
_SISE_JSON_URL = "https://api.finance.naver.com/siseJson.naver"

_REQUEST_TIMEOUT = 7
_MAX_RETRIES = 3
_RETRY_DELAY = 0.7


def _get(url: str, params: dict | None = None) -> requests.Response:
    last_exc = None
    for attempt in range(_MAX_RETRIES):
        try:
            resp = requests.get(url, params=params, headers=_HEADERS, timeout=_REQUEST_TIMEOUT)
            resp.raise_for_status()
            return resp
        except Exception as e:  # noqa: BLE001
            last_exc = e
            time.sleep(_RETRY_DELAY * (attempt + 1))
    raise RuntimeError(f"네이버 금융 요청 실패: {last_exc}")


def _to_number(text):
    """'1,234억원' / '12.34' / '-' 같은 문자열에서 숫자만 안전하게 추출."""
    if text is None:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", str(text))
    if cleaned in ("", "-", "."):
        return None
    try:
        return float(cleaned) if "." in cleaned else int(cleaned)
    except ValueError:
        return None


def _debug_dump(ticker: str, path: str = "naver_main_debug.html") -> str:
    """파싱이 안 될 때 원본 HTML을 파일로 저장해 구조를 직접 확인하기 위한 도우미."""
    resp = _get(_MAIN_URL, params={"code": ticker})
    resp.encoding = resp.apparent_encoding
    with open(path, "w", encoding="utf-8") as f:
        f.write(resp.text)
    return path


def get_market_snapshot(ticker: str) -> dict:
    """네이버 금융 종목 메인 페이지에서 현재가/시가총액/PER/PBR/EPS/BPS 등을 크롤링."""
    resp = _get(_MAIN_URL, params={"code": ticker})
    resp.encoding = resp.apparent_encoding
    soup = BeautifulSoup(resp.text, "html.parser")

    # 현재가: <p class="no_today"><em ...><span class="blind">80,500</span>...
    price_el = soup.select_one("p.no_today .blind")
    close_price = _to_number(price_el.get_text()) if price_el else None

    # 시가총액/상장주식수는 라벨이 단독으로 존재해 정확히 일치하는 라벨 기준으로 추출
    label_value: dict[str, str] = {}
    exact_targets = {"시가총액", "상장주식수"}
    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            cells = tr.find_all(["th", "td"])
            texts = [c.get_text(strip=True) for c in cells]
            for i, label in enumerate(texts):
                if label in exact_targets and label not in label_value and i + 1 < len(cells):
                    label_value[label] = cells[i + 1].get_text(strip=True)

    market_cap_eok = _to_number(label_value.get("시가총액"))  # 네이버는 억원 단위로 표기
    market_cap = int(market_cap_eok * 1e8) if market_cap_eok is not None else None
    shares_outstanding = _to_number(label_value.get("상장주식수"))

    # PER/PBR은 "PER l EPS(2024.xx)" / "PBR l BPS(2024.xx)" 처럼
    # 날짜/EPS/BPS와 한 셀에 병기된 라벨로 나오는 경우가 많아 정확히 일치하지 않음.
    # 1순위: 네이버가 실시간 강조 표시용으로 오래 써온 안정적인 id(#_per 등)로 시도
    # 2순위: 라벨에 "PER"/"PBR" 문자열이 포함된 행을 찾아 값 셀에서 숫자를 정규식 추출
    def _by_id(elem_id: str):
        el = soup.select_one(f"#{elem_id}")
        return _to_number(el.get_text()) if el else None

    def _by_label_contains(keyword: str, nth: int = 0):
        for table in soup.find_all("table"):
            for tr in table.find_all("tr"):
                cells = tr.find_all(["th", "td"])
                if not cells:
                    continue
                label = cells[0].get_text(strip=True)
                if keyword in label and len(cells) > 1:
                    value_text = cells[1].get_text(" ", strip=True)
                    numbers = re.findall(r"-?\d[\d,]*\.?\d*", value_text)
                    if len(numbers) > nth:
                        return _to_number(numbers[nth])
        return None

    per = _by_id("_per") or _by_label_contains("PER", nth=0)
    eps = _by_id("_eps") or _by_label_contains("PER", nth=1)
    pbr = _by_id("_pbr") or _by_label_contains("PBR", nth=0)
    bps = _by_id("_bps") or _by_label_contains("PBR", nth=1)

    if close_price is None or market_cap is None:
        raise RuntimeError(
            "네이버 금융에서 현재가/시가총액을 파싱하지 못했습니다. "
            "(페이지 구조 변경 가능성 - _debug_dump()로 원본 HTML을 확인해보세요)"
        )

    return {
        "as_of": datetime.now().strftime("%Y-%m-%d"),
        "close_price": close_price,
        "market_cap": market_cap,
        "shares_outstanding": int(shares_outstanding) if shares_outstanding else None,
        "per_market": per,
        "pbr_market": pbr,
        "eps_market": eps,
        "bps_market": bps,
    }


def _fetch_daily_close_series(symbol: str, start: datetime, end: datetime) -> pd.Series:
    """siseJson API로 일별 종가 시계열을 가져옴.
    종목코드(예: '005930')와 지수 심볼(예: 'KOSPI') 모두 이 API로 조회 가능.
    응답 형식: [['날짜','시가','고가','저가','종가','거래량'], ["20240102", ...], ...]
    """
    params = {
        "symbol": symbol,
        "requestType": 1,
        "startTime": start.strftime("%Y%m%d"),
        "endTime": end.strftime("%Y%m%d"),
        "timeframe": "day",
    }
    resp = _get(_SISE_JSON_URL, params=params)
    text = resp.text.strip()

    try:
        rows = ast.literal_eval(text)
    except (ValueError, SyntaxError) as e:
        raise RuntimeError(f"네이버 시세 데이터 파싱 실패 (응답 형식 변경 가능성): {e}")

    if not rows or len(rows) < 2:
        return pd.Series(dtype=float)

    header, data_rows = rows[0], rows[1:]
    df = pd.DataFrame(data_rows, columns=header)
    df["날짜"] = pd.to_datetime(df["날짜"].astype(str), format="%Y%m%d", errors="coerce")
    df["종가"] = pd.to_numeric(df["종가"], errors="coerce")
    df = df.dropna(subset=["날짜", "종가"]).sort_values("날짜")
    return df.set_index("날짜")["종가"]


def estimate_beta(ticker: str, years: int = 3, index_symbol: str = "KOSPI") -> float | None:
    """최근 N년 일간 수익률로 시장(코스피) 대비 베타를 추정 (단순 회귀 기울기).
    데이터가 부족하거나 조회 실패 시 None 반환 (호출부에서 기본값 1.0으로 대체됨).
    """
    end = datetime.now()
    start = end - timedelta(days=365 * years + 10)

    try:
        stock_close = _fetch_daily_close_series(ticker, start, end)
        index_close = _fetch_daily_close_series(index_symbol, start, end)
    except Exception:
        return None

    if stock_close.empty or index_close.empty:
        return None

    s_ret = stock_close.pct_change().dropna()
    i_ret = index_close.pct_change().dropna()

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

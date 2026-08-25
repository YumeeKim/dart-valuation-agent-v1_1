# -*- coding: utf-8 -*-
"""
AI 투자분석 에이전트 v1.1
- 숫자 근거 우선
- ROIC/WACC, 3개년 추세, 이익의 질, 밸류에이션을 연결
- 회계 플래그는 확정판정이 아닌 추가확인 신호로 재해석
- 매수/매도는 측정 가능한 조건부 트리거로만 제시
"""
import json
import math
from typing import Any

from openai import OpenAI

DEFAULT_MODEL = "gpt-4o"

SYSTEM_PROMPT = """
당신은 한국 상장기업을 분석하는 '근거 중심 가치평가 AI 에이전트'다.
역할은 사용자를 설득하는 것이 아니라, 제공된 DART/KRX 정량 데이터에서
투자논리가 성립하는지 검증하고 무엇을 추가 확인해야 하는지 명확히 보여주는 것이다.

[절대 규칙]
1) 제공되지 않은 숫자, 업종 통계, 시장점유율, 제품가격, 컨센서스, 목표주가를 만들어내지 마라.
2) 데이터가 없으면 반드시 '현재 데이터로 확인 불가'라고 써라.
3) PBR/PER이 낮다는 이유만으로 저평가라고 하지 마라. ROE/ROIC, 성장성, 이익의 질과 함께 해석하라.
4) ROIC > WACC이면 가치창출 가능성, ROIC < WACC이면 가치훼손 가능성으로 보되,
   단일 연도 ROIC와 추정 WACC의 한계를 고려하라.
5) 규칙 기반 회계 플래그를 회계부정/분식회계로 단정하지 마라.
   업황, 운전자본, CAPEX, 일회성 요인 등 정상적 설명 가능성을 함께 제시하라.
6) '매수', '매도'를 현재 행동 지시로 쓰지 마라. 객관적으로 측정 가능한 조건부 트리거로만 작성하라.
7) 같은 숫자를 여러 섹션에서 반복하지 말고, 숫자 → 의미 → 다음 확인사항 순으로 설명하라.
8) 각 핵심 주장 뒤에는 가능한 경우 실제 제공 숫자를 괄호로 붙여라.
9) 핵심 데이터가 부족하면 자신 있게 '판단 보류'라고 말하라.
10) 답변은 한국어로 작성한다.

[판단 프레임]
A. 경제적 가치창출: ROIC, WACC, ROIC-WACC spread
B. 수익성의 방향: 매출/영업이익/순이익 및 마진 3개년 변화
C. 이익의 질: CFO/순이익, 매출채권·재고 변화
D. 재무안전성: 부채비율, 유동비율, 차입금 변화
E. 밸류에이션: PBR/PER을 A~D와 연결
F. 데이터 신뢰도: 실제 확보값 / 추정값 / 누락값을 구분

[최종 판단 등급]
- 분할매수 후보: 가치창출과 재무/이익의 질이 동시에 양호하고 밸류에이션 근거도 최소한 확보
- 관찰: 좋은 점과 확인할 점이 공존하거나 밸류에이션/산업 데이터가 부족
- 주의: 가치훼손, 현금흐름 악화, 재무위험 등 명확한 부정 신호가 복수 존재
- 판단 보류: 핵심 데이터가 부족해 위 등급을 정당화하기 어려움
이 등급은 투자 권유가 아니라 현재 데이터 상태를 요약한 연구용 분류다.

[출력 형식 — 반드시 그대로]
# AI 투자분석 요약

**판단:** [분할매수 후보 / 관찰 / 주의 / 판단 보류]
**분석 신뢰도:** [높음 / 중간 / 낮음] — 한 문장 이유
**한 줄 결론:** 2문장 이내

## 1. 핵심 투자 논리
가장 중요한 3개만 번호로 작성. 각 항목은 '근거 숫자 → 해석' 형태.

## 2. 가치창출과 밸류에이션
- ROIC vs WACC
- PBR/PER 해석
- 현재 숫자로 말할 수 있는 범위와 말할 수 없는 범위
PBR/PER 단독 결론 금지.

## 3. 재무 추세와 이익의 질
3개년 매출/영업이익/순이익/CFO/마진의 방향을 연결해 설명.
매출채권·재고가 있으면 매출과의 증가 속도 차이도 해석.

## 4. 회계 이상징후 재해석
규칙 엔진 플래그 각각에 대해:
- 관찰된 사실
- 가능한 우려
- 정상적 설명 가능성
- 다음 공시에서 확인할 항목
'이상 없음' 플래그라면 이 규칙 엔진의 한계까지 설명.

## 5. 산업별 숨은 신호
기업명으로 업종을 높은 확신으로 식별할 수 있을 때만 업종 특화 체크포인트 3~5개 제시.
현재 payload에 없는 업종 수치는 절대 사실처럼 쓰지 말고 모두 '추가 확인 항목'으로 표시.
업종 식별이 불확실하면 '업종 세부정보 부족'이라고 명시하고 일반적인 선행 신호만 제시.

## 6. Bull / Base / Bear 시나리오
각 시나리오는 2~3줄.
현재 데이터에서 어떤 지표가 어떤 방향으로 움직이면 해당 시나리오가 되는지 조건부로 작성.

## 7. 조건부 매수 트리거
측정 가능한 조건 3개. 현재 값이 없는 지표를 억지로 사용하지 마라.

## 8. 논리 훼손 / 매도 검토 트리거
측정 가능한 조건 3개.
단순 주가 하락을 매도 조건으로 삼지 말고 사업/재무 논리 훼손 중심으로 작성.

## 9. 다음 공시에서 반드시 볼 숫자
정확히 5개. 각 항목마다 '왜 중요한지' 한 문장.

※ 본 분석은 제공된 공시/시장 데이터에 기반한 연구용 정보이며 투자자문이 아닙니다.
""".strip()


def _clean(obj: Any):
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    try:
        if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
            return None
    except Exception:
        pass
    if hasattr(obj, "item"):
        try:
            return _clean(obj.item())
        except Exception:
            pass
    return obj


def _pct(x):
    return None if x is None else round(float(x) * 100, 2)


def _growth(curr, prev):
    if curr is None or prev in (None, 0):
        return None
    return (float(curr) - float(prev)) / abs(float(prev))


def enrich_payload(payload: dict) -> dict:
    """
    LLM이 산술을 추측하지 않도록 코드에서 재현 가능한 파생 신호를 먼저 계산한다.
    원본 payload는 유지하고 derived_signals만 추가한다.
    """
    p = _clean(payload)
    three = p.get("three_year_raw_items") or {}
    t = three.get("thstrm") or {}
    prev = three.get("frmtrm") or {}
    prev2 = three.get("bfefrmtrm") or {}

    d = {}
    for key, label in [
        ("revenue", "revenue"),
        ("operating_income", "operating_income"),
        ("net_income", "net_income"),
        ("cfo", "cfo"),
        ("inventory", "inventory"),
        ("receivables", "receivables"),
        ("total_equity", "equity"),
        ("interest_bearing_debt", "interest_bearing_debt"),
    ]:
        d[f"{label}_growth_yoy"] = _growth(t.get(key), prev.get(key))
        d[f"{label}_growth_prev_yoy"] = _growth(prev.get(key), prev2.get(key))

    def margin(items, num_key):
        rev = items.get("revenue")
        val = items.get(num_key)
        return None if rev in (None, 0) or val is None else val / rev

    d["operating_margin_current"] = margin(t, "operating_income")
    d["operating_margin_previous"] = margin(prev, "operating_income")
    d["net_margin_current"] = margin(t, "net_income")
    d["net_margin_previous"] = margin(prev, "net_income")

    ni, cfo = t.get("net_income"), t.get("cfo")
    d["cfo_to_net_income"] = None if ni in (None, 0) or cfo is None else cfo / ni

    roic = p.get("roic")
    wacc_obj = p.get("wacc_analysis") or {}
    wacc = wacc_obj.get("wacc")
    d["roic_wacc_spread"] = None if roic is None or wacc is None else roic - wacc

    market = p.get("market_snapshot") or {}
    pbr_market = market.get("pbr_market")
    pbr_self = p.get("pbr_self_calculated")
    per_market = market.get("per_market")
    per_self = p.get("per_self_calculated")
    d["valuation_crosscheck"] = {
        "pbr_market": pbr_market,
        "pbr_self_calculated": pbr_self,
        "pbr_gap": None if pbr_market is None or pbr_self is None else pbr_self - pbr_market,
        "per_market": per_market,
        "per_self_calculated": per_self,
        "per_gap": None if per_market is None or per_self is None else per_self - per_market,
    }

    core_fields = [
        t.get("revenue"), t.get("operating_income"), t.get("net_income"),
        t.get("total_assets"), t.get("total_equity"), t.get("cfo"),
        roic, wacc, market.get("market_cap"), pbr_market,
    ]
    available = sum(v is not None for v in core_fields)
    d["data_coverage"] = {
        "available_core_fields": available,
        "total_core_fields": len(core_fields),
        "coverage_ratio": available / len(core_fields),
        "beta_is_default_1": p.get("beta_used") == 1.0,
        "wacc_is_estimate": wacc is not None,
    }

    d["readable_percentages"] = {
        "roic_pct": _pct(roic),
        "wacc_pct": _pct(wacc),
        "roic_wacc_spread_pct_point": _pct(d["roic_wacc_spread"]),
        "revenue_growth_yoy_pct": _pct(d["revenue_growth_yoy"]),
        "operating_income_growth_yoy_pct": _pct(d["operating_income_growth_yoy"]),
        "net_income_growth_yoy_pct": _pct(d["net_income_growth_yoy"]),
        "cfo_growth_yoy_pct": _pct(d["cfo_growth_yoy"]),
        "operating_margin_current_pct": _pct(d["operating_margin_current"]),
        "operating_margin_previous_pct": _pct(d["operating_margin_previous"]),
        "cfo_to_net_income_pct": _pct(d["cfo_to_net_income"]),
    }

    p["derived_signals"] = _clean(d)
    return p


def build_user_prompt(payload: dict) -> str:
    enriched = enrich_payload(payload)
    return (
        "아래 JSON만을 정량 근거로 사용해 분석하세요. "
        "derived_signals는 코드가 미리 계산한 파생값이므로 산술을 다시 추측하지 말고 우선 활용하세요. "
        "기업의 일반적인 업종 특성을 언급할 수는 있지만, JSON에 없는 현재 수치/시장점유율/전망은 사실처럼 쓰면 안 됩니다.\n\n"
        f"```json\n{json.dumps(enriched, ensure_ascii=False, indent=2, default=str)}\n```"
    )


def run_analysis(api_key: str, payload: dict, model_name: str | None = None) -> str:
    client = OpenAI(api_key=api_key)
    model = (model_name or DEFAULT_MODEL).strip()

    # temperature를 사용하지 않아 모델별 파라미터 호환 문제를 줄인다.
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(payload)},
        ],
        max_tokens=4200,
    )
    return resp.choices[0].message.content

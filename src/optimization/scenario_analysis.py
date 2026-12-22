"""
Stratejik Senaryo ve Karar Destek Analizörü (Scenario Analysis & Decision Support).
1. EV (Elektrikli Kamyon) Dönüşüm Analizi
2. Filo Boyutlandırma ve Vardiya Optimizasyonu
3. Sezonluk / Bayram Atık Artış Stres Testi (+%25 Hacim)
"""

from dataclasses import dataclass
from typing import Dict, Any


@dataclass
class EVTransitionAnalysis:
    total_km_annual: float
    diesel_annual_cost_try: float
    diesel_annual_liters: float
    diesel_co2_tonnes: float
    ev_kwh_consumption_annual: float # ~1.2 kWh / km
    ev_electricity_cost_try: float   # 4.5 TL / kWh ticari tarife
    ev_annual_cost_savings_try: float
    ev_co2_tonnes: float             # Şebeke emisyon faktörü ~0.45 kg CO2/kWh
    ev_net_co2_reduction_tonnes: float
    fleet_payback_years: float       # Kamyon başına batarya/araç farkı amortismanı


def analyze_ev_transition(
    annual_optimized_km: float,
    fleet_size: int = 35,
    diesel_price_try: float = 45.0,
    electricity_price_try: float = 4.5,
    ev_kwh_per_km: float = 1.25,
    ev_truck_capex_premium_eur: float = 120000.0, # Dizel vs EV farkı (~120k €)
    eur_try_rate: float = 40.0
) -> Dict[str, Any]:
    """Elektrikli çöp kamyonu dönüşümünün (EV Fleet Transition) fizibilite ve TCO analizini yapar."""
    diesel_l_per_100km = 38.0
    diesel_liters_annual = (annual_optimized_km / 100.0) * diesel_l_per_100km
    diesel_cost_annual = diesel_liters_annual * diesel_price_try
    diesel_co2_annual = (diesel_liters_annual * 2.68) / 1000.0  # Ton

    ev_kwh_annual = annual_optimized_km * ev_kwh_per_km
    ev_elec_cost_annual = ev_kwh_annual * electricity_price_try
    ev_co2_annual = (ev_kwh_annual * 0.42) / 1000.0  # Türkiye şebeke ortalaması ~0.42 kg/kWh

    annual_opex_savings = diesel_cost_annual - ev_elec_cost_annual
    net_co2_saved = diesel_co2_annual - ev_co2_annual

    # Toplam Yatırım Farkı (Capex Premium)
    total_capex_premium_try = fleet_size * ev_truck_capex_premium_eur * eur_try_rate
    payback_years = total_capex_premium_try / max(1.0, annual_opex_savings)

    return {
        "annual_mileage_km": round(annual_optimized_km, 1),
        "fleet_size": fleet_size,
        "diesel_fleet": {
            "annual_fuel_liters": round(diesel_liters_annual, 0),
            "annual_fuel_cost_try": round(diesel_cost_annual, 2),
            "annual_co2_tonnes": round(diesel_co2_annual, 1)
        },
        "ev_fleet": {
            "annual_kwh": round(ev_kwh_annual, 0),
            "annual_electricity_cost_try": round(ev_elec_cost_annual, 2),
            "annual_co2_tonnes": round(ev_co2_annual, 1)
        },
        "financial_and_green_impact": {
            "annual_opex_savings_try": round(annual_opex_savings, 2),
            "annual_opex_savings_pct": round((annual_opex_savings / diesel_cost_annual) * 100.0, 1),
            "annual_co2_reduction_tonnes": round(net_co2_saved, 1),
            "annual_co2_reduction_pct": round((net_co2_saved / diesel_co2_annual) * 100.0, 1),
            "estimated_payback_years": round(payback_years, 1)
        }
    }


def analyze_seasonal_spike(baseline_daily_waste_tonnes: float, spike_percentage: float = 25.0) -> Dict[str, Any]:
    """Yaz ayları ve bayram dönemlerinde atık hacmi %25 arttığında filo stres testi."""
    spiked_waste = baseline_daily_waste_tonnes * (1.0 + spike_percentage / 100.0)
    extra_tonnes = spiked_waste - baseline_daily_waste_tonnes
    extra_trips_needed = int(round(extra_tonnes / 7.5))  # 7.5 tonluk kamyon başına ekstra sefer
    
    return {
        "normal_daily_waste_tonnes": round(baseline_daily_waste_tonnes, 1),
        "spike_percentage": spike_percentage,
        "spiked_daily_waste_tonnes": round(spiked_waste, 1),
        "additional_waste_tonnes": round(extra_tonnes, 1),
        "additional_depot_trips_needed_daily": extra_trips_needed,
        "recommended_extra_reserve_trucks": max(2, extra_trips_needed // 3)
    }

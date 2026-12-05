#pragma once

#include <cstddef>
#include <optional>
#include <string>
#include <vector>

namespace portfolio {

struct ReturnPanel {
    std::vector<std::string> assets;
    // Includes initial cash valuation; values has one row per later session.
    std::vector<std::string> sessions;
    std::vector<std::vector<double>> values;
};

// Null returns distinguish unavailable intervals from an explicitly valued zero.
struct LifecycleObservation {
    std::string state;
    std::optional<double> total_return;
    std::optional<double> settlement_factor;
    std::string source_ref;
};

struct LifecyclePanel {
    std::vector<std::string> assets;
    std::vector<std::string> sessions;
    std::vector<std::string> initial_states;
    std::vector<std::vector<LifecycleObservation>> observations;
    std::string bankruptcy_policy = "absorbing_zero_cancel_targets";
};

struct Target {
    std::size_t signal_index;
    std::vector<double> weights;
};

struct SimulationConfig {
    double initial_capital;
    double cost_bps_per_side;
    double max_weight;
};

struct EquityRow {
    std::string session;
    double equity_before_trades;
    double costs;
    double equity_after_trades;
    double net_daily_return;
    double gross_traded_notional;
    double cash;
};

struct HoldingRow {
    std::string session;
    std::string asset_id;
    double exposure;
    double weight;
};

struct TradeRow {
    std::string signal_session;
    std::string execution_session;
    std::string asset_id;
    double pre_exposure;
    double post_exposure;
    double signed_traded_notional;
    double allocated_cost;
    std::string execution_status = "filled";
};

struct SettlementRow {
    std::string session;
    std::string asset_id;
    double entering_exposure;
    double settlement_factor;
    double cash_proceeds;
    std::string source_ref;
};

struct SimulationResult {
    std::vector<EquityRow> equity;
    std::vector<HoldingRow> holdings;
    std::vector<TradeRow> trades;
    std::vector<SettlementRow> settlements;
};

// No file I/O, scheduling, statistical estimates or weight repairs.
SimulationResult run_backtest(const ReturnPanel& returns,
                              const std::vector<Target>& targets,
                              const SimulationConfig& config);

SimulationResult run_lifecycle_backtest(const LifecyclePanel& panel,
                                       const std::vector<Target>& targets,
                                       const SimulationConfig& config);

}  // namespace portfolio

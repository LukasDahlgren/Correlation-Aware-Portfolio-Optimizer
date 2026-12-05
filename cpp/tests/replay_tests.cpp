#include "portfolio/replay.hpp"

#include <cmath>
#include <functional>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
void check(bool condition, const std::string& message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}
void close(double actual, double expected) {
    check(std::abs(actual - expected) <= 1e-8 + 1e-10 * std::abs(expected),
          "Value differs from hand calculation");
}
void rejects(const std::function<void()>& action) {
    bool failed = false;
    try {
        action();
    } catch (const std::runtime_error&) {
        failed = true;
    }
    check(failed, "Invalid input unexpectedly succeeded");
}
portfolio::LifecycleObservation marked(const std::string& state, double value) {
    return {state, value, std::nullopt, "invented total-return mark"};
}
portfolio::LifecycleObservation absent(const std::string& state) {
    return {state, std::nullopt, std::nullopt, "invented lifecycle state"};
}
portfolio::LifecycleObservation settled(double factor) {
    return {"settled", std::nullopt, factor, "invented net cash settlement"};
}

void lifecycle_cases() {
    portfolio::SimulationConfig config{1000, 0, 1};
    portfolio::LifecyclePanel panel{{"A", "B"},
        {"2024-01-29", "2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"},
        {"active", "prelisting"},
        {{marked("active", 0.8), absent("active")},
         {marked("suspended", 0.1), marked("active", 0.2)},
         {settled(0.4), marked("active", 0.0)},
         {absent("settled"), marked("active", 0.1)}}};
    std::vector<portfolio::Target> targets{{0, {1, 0}}, {2, {0, 1}}};
    auto result = portfolio::run_lifecycle_backtest(panel, targets, config);
    close(result.equity[0].equity_after_trades, 1000);  // First listing close is not a return.
    close(result.equity[1].equity_after_trades, 1100);  // Explicit suspended mark.
    close(result.equity[2].equity_after_trades, 440);   // Entire final interval in payout.
    close(result.equity[3].equity_after_trades, 484);
    check(result.settlements.size() == 1, "Settlement must not repeat");
    close(result.settlements[0].entering_exposure, 1100);
    close(result.settlements[0].cash_proceeds, 440);
    close(result.trades[2].signed_traded_notional, 0);  // Payout is not a sale.
    close(result.trades[3].signed_traded_notional, 440);
    check(result.trades[0].execution_status == "filled", "Unexpected normal execution status");

    auto gain = panel;
    gain.observations[2][0].settlement_factor = 1.4;
    auto gain_result = portfolio::run_lifecycle_backtest(gain, targets, config);
    close(gain_result.settlements[0].cash_proceeds, 1540);
    close(gain_result.equity[2].equity_after_trades, 1540);
    close(gain_result.equity[2].costs, 0);

    // Settling an unheld asset still retains its transition/evidence with zero payout.
    auto unheld = panel;
    unheld.initial_states[1] = "active";
    unheld.observations[0][1] = settled(2);
    for (std::size_t day = 1; day < unheld.observations.size(); ++day) {
        unheld.observations[day][1] = absent("settled");
    }
    auto zero_row = portfolio::run_lifecycle_backtest(unheld, {{0, {1, 0}}}, config);
    check(zero_row.settlements.size() == 2, "Missing unheld settlement");
    close(zero_row.settlements[0].entering_exposure, 0);
    close(zero_row.settlements[0].cash_proceeds, 0);

    auto invalid = panel;
    invalid.observations[1][0].total_return = std::nullopt;
    rejects([&] { portfolio::run_lifecycle_backtest(invalid, targets, config); });
    invalid = panel;
    invalid.observations[2][0].settlement_factor = std::nullopt;
    rejects([&] { portfolio::run_lifecycle_backtest(invalid, targets, config); });
    invalid = panel;
    invalid.observations[2][0].total_return = 0.2;
    rejects([&] { portfolio::run_lifecycle_backtest(invalid, targets, config); });
    invalid = panel;
    invalid.observations[3][0] = marked("active", 0.0);  // Stable ID cannot resurrect.
    rejects([&] { portfolio::run_lifecycle_backtest(invalid, targets, config); });
    invalid = panel;
    invalid.observations[2][0].settlement_factor = -0.1;
    rejects([&] { portfolio::run_lifecycle_backtest(invalid, targets, config); });
    invalid = panel;
    invalid.observations[0][0].source_ref = "newline\nsource";
    rejects([&] { portfolio::run_lifecycle_backtest(invalid, targets, config); });
    invalid = panel;
    invalid.observations[0][0].total_return = -1;  // Loss uses explicit settlement, not return -1.
    rejects([&] { portfolio::run_lifecycle_backtest(invalid, targets, config); });

    // First-close listing cannot be bought from a signal before it existed.
    rejects([&] { portfolio::run_lifecycle_backtest(panel, {{0, {0, 1}}}, config); });
    // A later execution may not buy a now-suspended asset.
    rejects([&] { portfolio::run_lifecycle_backtest(panel, {{0, {1, 0}}, {1, {1, 0}}}, config); });
    // Zero target is not permission to sell an existing suspended holding.
    rejects([&] { portfolio::run_lifecycle_backtest(panel, {{0, {1, 0}}, {1, {0, 1}}}, config); });
    rejects([&] { portfolio::run_lifecycle_backtest(panel, {{0, {1, -1e-12}}}, config); });

    // Fee-root roundoff cannot leave artificial capital after a complete loss.
    auto loss = panel;
    loss.initial_states[1] = "active";
    loss.observations[0][1] = marked("active", 0);
    loss.observations[1][0] = settled(0);
    loss.observations[2][0] = absent("settled");
    loss.observations[3][0] = absent("settled");
    config.cost_bps_per_side = 10;
    // A's signal was active; its due purchase is cancelled when it settles bankrupt.
    auto bankrupt = portfolio::run_lifecycle_backtest(loss,
        {{0, {1, 0}}, {1, {1, 0}}, {2, {0, 1}}}, config);
    check(bankrupt.equity[1].equity_after_trades == 0, "Total loss must be exact zero");
    check(bankrupt.equity[1].net_daily_return == -1, "Loss session must return -1");
    for (std::size_t day = 2; day < bankrupt.equity.size(); ++day) {
        check(bankrupt.equity[day].equity_after_trades == 0 &&
              bankrupt.equity[day].net_daily_return == 0 &&
              bankrupt.equity[day].cash == 0, "Bankruptcy must be absorbing");
    }
    for (std::size_t trade = 2; trade < bankrupt.trades.size(); ++trade) {
        check(bankrupt.trades[trade].execution_status == "bankrupt_cancelled" &&
              bankrupt.trades[trade].signed_traded_notional == 0 &&
              bankrupt.trades[trade].allocated_cost == 0, "Bankrupt targets must cancel exactly");
    }
    for (std::size_t row = 2; row < bankrupt.holdings.size(); ++row) {
        check(bankrupt.holdings[row].exposure == 0 && bankrupt.holdings[row].weight == 0,
              "Bankrupt exposure and realized weight must be exactly zero");
    }
    // Initial fee-root cancellation residual scales with capital; it must not
    // invent residual cash or reject a fully invested, then fully lost holding.
    config.initial_capital = 1e12;
    auto large_bankrupt = portfolio::run_lifecycle_backtest(loss,
        {{0, {1, 0}}, {1, {1, 0}}, {2, {0, 1}}}, config);
    check(large_bankrupt.equity[0].cash == 0, "Unit budget must leave exact zero cash");
    check(large_bankrupt.equity[1].equity_after_trades == 0 &&
          large_bankrupt.equity[1].net_daily_return == -1,
          "Large fee-bearing total loss must produce exact bankruptcy");
    check(large_bankrupt.trades[2].execution_status == "bankrupt_cancelled",
          "Large-capital bankruptcy must cancel its pending target");
    config.initial_capital = 1000;
    // A genuine declared residual budget remains cash after a loss, however small.
    auto residual = portfolio::run_lifecycle_backtest(loss, {{0, {1 - 1e-10, 0}}}, config);
    check(residual.equity[1].equity_after_trades > 0, "Do not infer bankruptcy from a threshold");
}
}  // namespace

int main() {
    try {
        portfolio::ReturnPanel panel{{"A", "B"},
            {"2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"},
            {{0.9, -0.5}, {0.1, -0.1}, {0.0, 0.1}}};
        std::vector<portfolio::Target> targets{{0, {0.6, 0.4}}};
        portfolio::SimulationConfig config{1000, 100, 1};
        auto result = portfolio::run_backtest(panel, targets, config);
        double deployed = 1000 / 1.01;
        close(result.equity[0].equity_before_trades, 1000);  // Initial interval is cash.
        close(result.equity[0].equity_after_trades, deployed);
        close(result.equity[0].costs, 1000 - deployed);
        close(result.equity[1].equity_after_trades, deployed * 1.02);
        close(result.holdings[2].weight, 0.66 / 1.02);  // Drift, no daily reset.
        check(result.trades.size() == 2, "Unexpected unscheduled/terminal trades");

        targets.push_back({1, {0.0, 1.0}});
        result = portfolio::run_backtest(panel, targets, config);
        close(result.trades[2].post_exposure, 0);
        close(result.trades[2].signed_traded_notional, -deployed * 0.66);
        close(result.equity[1].costs,
              std::abs(result.trades[2].signed_traded_notional) * 0.01 +
              std::abs(result.trades[3].signed_traded_notional) * 0.01);
        close(result.equity[2].equity_after_trades,
              result.equity[1].equity_after_trades * 1.1);

        config.cost_bps_per_side = 0;
        result = portfolio::run_backtest(panel, targets, config);
        close(result.equity[0].equity_after_trades, 1000);
        close(result.equity[1].equity_after_trades, 1020);
        close(result.equity[2].equity_after_trades, 1122);

        auto future = panel;
        future.values[2] = {-0.8, 2.0};
        auto mutated = portfolio::run_backtest(future, targets, config);
        close(mutated.equity[1].equity_after_trades, result.equity[1].equity_after_trades);

        auto invalid = targets;
        invalid[0].weights = {0.4, 0.4};
        rejects([&] { portfolio::run_backtest(panel, invalid, config); });
        invalid = targets;
        invalid[1].signal_index = 3;
        rejects([&] { portfolio::run_backtest(panel, invalid, config); });
        auto missing = panel;
        missing.values[0].pop_back();
        rejects([&] { portfolio::run_backtest(missing, targets, config); });
        auto nonfinite = panel;
        nonfinite.values[1][0] = std::numeric_limits<double>::infinity();
        rejects([&] { portfolio::run_backtest(nonfinite, targets, config); });
        nonfinite.values[1][0] = -1;
        rejects([&] { portfolio::run_backtest(nonfinite, targets, config); });
        config.cost_bps_per_side = 10000;
        rejects([&] { portfolio::run_backtest(panel, targets, config); });
        lifecycle_cases();
        std::cout << "Accounting, delay, drift, costs, lifecycle and validation passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}

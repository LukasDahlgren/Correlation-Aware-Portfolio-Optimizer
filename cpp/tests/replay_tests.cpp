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
        std::cout << "Accounting, delay, drift, costs, changes and validation passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}

#include "portfolio/replay.hpp"

#include <algorithm>
#include <cmath>
#include <set>
#include <stdexcept>

namespace portfolio {
namespace {
constexpr double weight_tolerance = 1e-8;
constexpr double root_tolerance = 1e-14;

// Nonoverlapping partials preserve small cash residuals when large purchases,
// sales and fees cancel. A plain long-double sum can still lose those bits.
double sum(const std::vector<double>& values) {
    std::vector<double> partials;
    for (double value : values) {
        std::size_t next = 0;
        for (double partial : partials) {
            if (std::abs(value) < std::abs(partial)) {
                std::swap(value, partial);
            }
            double high = value + partial;
            double low = partial - (high - value);
            if (low != 0) {
                partials[next++] = low;
            }
            value = high;
        }
        partials.resize(next);
        partials.push_back(value);
    }
    double total = 0;
    for (double partial : partials) {
        total += partial;
    }
    return total;
}

void require(bool condition, const std::string& message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

void close(double actual, double expected, const std::string& description) {
    double tolerance = 1e-8 + 1e-10 * std::max(std::abs(actual), std::abs(expected));
    require(std::isfinite(actual) && std::isfinite(expected) &&
                std::abs(actual - expected) <= tolerance,
            description + ": currency reconciliation failed");
}

void check_state(const std::vector<double>& exposures, double cash, double equity) {
    require(std::isfinite(equity) && equity > 0, "Equity must be finite and positive");
    double balance_tolerance = 1e-8 + weight_tolerance * equity;
    require(std::isfinite(cash) && cash >= -balance_tolerance, "Invalid cash balance");
    for (double exposure : exposures) {
        require(std::isfinite(exposure) && exposure >= -balance_tolerance,
                "Invalid exposure balance");
    }
    auto terms = exposures;
    terms.push_back(cash);
    close(sum(terms), equity, "Cash plus exposures");
}

void validate_structure(const std::vector<std::string>& assets,
                        const std::vector<std::string>& sessions,
                        const std::vector<Target>& targets,
                        const SimulationConfig& config, bool strict_nonnegative) {
    require(!assets.empty(), "At least one asset is required");
    std::set<std::string> unique_assets;
    for (const auto& asset : assets) {
        require(!asset.empty() && asset != "session", "Invalid asset ID");
        for (unsigned char character : asset) {
            require(character >= 32, "Control character in asset ID");
        }
        require(unique_assets.insert(asset).second, "Duplicate asset ID");
    }
    require(sessions.size() >= 2, "Incomplete session calendar");
    for (std::size_t index = 0; index < sessions.size(); ++index) {
        require(!sessions[index].empty(), "Empty session");
        if (index > 0) {
            require(sessions[index] > sessions[index - 1],
                    "Sessions must be strictly chronological");
        }
    }
    require(std::isfinite(config.initial_capital) && config.initial_capital > 0,
            "Invalid initial capital");
    require(std::isfinite(config.cost_bps_per_side) && config.cost_bps_per_side >= 0 &&
                config.cost_bps_per_side < 10000, "Invalid cost in basis points");
    require(std::isfinite(config.max_weight) && config.max_weight > 0 &&
                config.max_weight <= 1 && assets.size() * config.max_weight >= 1,
            "Invalid or infeasible weight cap");
    require(!targets.empty() && targets.front().signal_index == 0,
            "Initial deployment target is required");
    std::size_t previous = 0;
    for (std::size_t index = 0; index < targets.size(); ++index) {
        const auto& target = targets[index];
        require(target.signal_index < sessions.size() - 1,
                "Target execution falls beyond evaluation");
        require(index == 0 || target.signal_index > previous,
                "Targets must be strictly chronological");
        previous = target.signal_index;
        require(target.weights.size() == assets.size(), "Incomplete target vector");
        for (double weight : target.weights) {
            require(std::isfinite(weight) && weight >= (strict_nonnegative ? 0 : -weight_tolerance) &&
                        weight <= config.max_weight + weight_tolerance,
                    "Invalid target weight");
        }
        require(std::abs(sum(target.weights) - 1) <= weight_tolerance,
                "Target weights must sum to one");
    }
}

void validate(const ReturnPanel& panel, const std::vector<Target>& targets,
              const SimulationConfig& config) {
    validate_structure(panel.assets, panel.sessions, targets, config, false);
    require(panel.values.size() + 1 == panel.sessions.size(),
            "Return sessions/dimensions are incomplete");
    for (const auto& row : panel.values) {
        require(row.size() == panel.assets.size(), "Incomplete return vector");
        for (double value : row) {
            require(std::isfinite(value) && value > -1, "Invalid decimal total return");
        }
    }
}

bool valid_state(const std::string& state) {
    return state == "prelisting" || state == "active" ||
           state == "suspended" || state == "settled";
}

void validate_lifecycle(const LifecyclePanel& panel, const std::vector<Target>& targets,
                        const SimulationConfig& config) {
    validate_structure(panel.assets, panel.sessions, targets, config, true);
    require(panel.bankruptcy_policy == "absorbing_zero_cancel_targets",
            "Unsupported bankruptcy policy");
    require(panel.initial_states.size() == panel.assets.size(), "Incomplete initial states");
    require(panel.observations.size() + 1 == panel.sessions.size(),
            "Lifecycle sessions/dimensions are incomplete");
    auto previous = panel.initial_states;
    for (const auto& state : previous) {
        require(valid_state(state), "Unknown initial lifecycle state");
    }
    for (const auto& row : panel.observations) {
        require(row.size() == panel.assets.size(), "Incomplete lifecycle observation vector");
        for (std::size_t asset = 0; asset < row.size(); ++asset) {
            const auto& cell = row[asset];
            require(valid_state(cell.state), "Unknown lifecycle state");
            require(!cell.source_ref.empty(), "Invalid lifecycle source reference");
            for (unsigned char character : cell.source_ref) {
                require(character >= 32, "Control character in lifecycle source reference");
            }
            bool ordinary = (previous[asset] == "active" || previous[asset] == "suspended") &&
                            (cell.state == "active" || cell.state == "suspended");
            bool settlement = (previous[asset] == "active" || previous[asset] == "suspended") &&
                              cell.state == "settled";
            bool absent = (previous[asset] == "prelisting" &&
                           (cell.state == "prelisting" || cell.state == "active")) ||
                          (previous[asset] == "settled" && cell.state == "settled");
            require(ordinary || settlement || absent, "Invalid lifecycle state transition");
            if (ordinary) {
                require(cell.total_return.has_value() && std::isfinite(*cell.total_return) &&
                            *cell.total_return > -1 && !cell.settlement_factor.has_value(),
                        "Valued active/suspended interval requires only a finite return > -1");
            } else if (settlement) {
                require(!cell.total_return.has_value() && cell.settlement_factor.has_value() &&
                            std::isfinite(*cell.settlement_factor) && *cell.settlement_factor >= 0,
                        "Settlement requires only a finite nonnegative payout factor");
            } else {
                require(!cell.total_return.has_value() && !cell.settlement_factor.has_value(),
                        "Absent/first-listing interval requires null return and payout");
            }
            previous[asset] = cell.state;
        }
    }
    // Signal-close availability is known before delayed execution.
    for (const auto& target : targets) {
        for (std::size_t asset = 0; asset < panel.assets.size(); ++asset) {
            const auto& state = target.signal_index == 0
                ? panel.initial_states[asset]
                : panel.observations[target.signal_index - 1][asset].state;
            require(target.weights[asset] == 0 || state == "active",
                    "Positive target requires active asset at signal close");
        }
    }
}

void check_lifecycle_state(const std::vector<double>& exposures, double cash, double equity) {
    require(std::isfinite(equity) && equity >= 0, "Equity must be finite and nonnegative");
    if (equity == 0) {
        require(cash == 0, "Bankrupt cash must be exactly zero");
        for (double exposure : exposures) {
            require(exposure == 0, "Bankrupt exposures must be exactly zero");
        }
        return;
    }
    check_state(exposures, cash, equity);
}

// Solve z + c * sum(abs(w*z - h/E)) - 1 = 0 in normalized equity units.
// Bisection is independent of the Python oracle's Brent solver. With sum(w)
// near one and c < 1 the function is strictly increasing. No clipping or
// renormalization is used. Reconciliation below checks the actual currency fees.
double solve_fraction(const std::vector<double>& exposures, double equity,
                      const std::vector<double>& weights, double cost_rate) {
    auto equation = [&](double fraction) {
        std::vector<double> notionals;
        for (std::size_t index = 0; index < weights.size(); ++index) {
            notionals.push_back(std::abs(weights[index] * fraction - exposures[index] / equity));
        }
        return fraction + cost_rate * sum(notionals) - 1;
    };
    double low = 0;
    double high = 1;
    require(equation(low) < 0 && equation(high) >= 0,
            "Insolvent rebalance: no positive self-financing equity");
    if (equation(high) == 0) {
        return high;
    }
    for (int iteration = 0; iteration < 100; ++iteration) {
        double middle = low + (high - low) / 2;
        double residual = equation(middle);
        if (residual == 0 || high - low <= root_tolerance) {
            return middle;
        }
        if (residual < 0) {
            low = middle;
        } else {
            high = middle;
        }
    }
    throw std::runtime_error("Self-financing fee solve did not converge");
}
}  // namespace

SimulationResult run_backtest(const ReturnPanel& panel,
                              const std::vector<Target>& targets,
                              const SimulationConfig& config) {
    validate(panel, targets, config);
    SimulationResult result;
    std::vector<double> exposures(panel.assets.size(), 0);
    double cash = config.initial_capital;
    double previous_equity = config.initial_capital;
    double cost_rate = config.cost_bps_per_side / 10000;
    std::size_t next_target = 0;
    for (std::size_t day = 0; day < panel.values.size(); ++day) {
        const auto& session = panel.sessions[day + 1];
        try {
            for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                exposures[asset] *= 1 + panel.values[day][asset];
            }
            auto terms = exposures;
            terms.push_back(cash);
            double pre_equity = sum(terms);
            check_state(exposures, cash, pre_equity);
            double post_equity = pre_equity;
            double costs = 0;
            double gross_notional = 0;
            if (next_target < targets.size() && targets[next_target].signal_index == day) {
                const auto& target = targets[next_target];
                double fraction = solve_fraction(exposures, pre_equity, target.weights, cost_rate);
                double solved_equity = fraction * pre_equity;
                std::vector<double> fees;
                std::vector<double> notionals;
                std::vector<double> cash_terms{cash};
                for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                    double before = exposures[asset];
                    double after = target.weights[asset] * solved_equity;
                    double trade = after - before;
                    double fee = cost_rate * std::abs(trade);
                    exposures[asset] = after;
                    fees.push_back(fee);
                    notionals.push_back(std::abs(trade));
                    cash_terms.push_back(-trade);
                    cash_terms.push_back(-fee);
                    result.trades.push_back({panel.sessions[target.signal_index], session,
                                             panel.assets[asset], before, after, trade, fee});
                }
                costs = sum(fees);
                gross_notional = sum(notionals);
                post_equity = pre_equity - costs;
                cash = sum(cash_terms);
                close(solved_equity, post_equity, "Self-financing fee equation");
                check_state(exposures, cash, post_equity);
                for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                    require(std::abs(exposures[asset] / post_equity - target.weights[asset]) <=
                                weight_tolerance, "Post-trade weight differs from target");
                }
                ++next_target;
            }
            double net_return = post_equity / previous_equity - 1;
            require(std::isfinite(net_return), "Nonfinite net return");
            close(post_equity, pre_equity - costs, "Equity less fees");
            check_state(exposures, cash, post_equity);
            result.equity.push_back({session, pre_equity, costs, post_equity,
                                     net_return, gross_notional, cash});
            for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                result.holdings.push_back({session, panel.assets[asset], exposures[asset],
                                           exposures[asset] / post_equity});
            }
            previous_equity = post_equity;
        } catch (const std::exception& error) {
            throw std::runtime_error("Session " + session + ": " + error.what());
        }
    }
    require(next_target == targets.size(), "Unexecuted target remains");
    return result;
}
SimulationResult run_lifecycle_backtest(const LifecyclePanel& panel,
                                       const std::vector<Target>& targets,
                                       const SimulationConfig& config) {
    validate_lifecycle(panel, targets, config);
    SimulationResult result;
    std::vector<double> exposures(panel.assets.size(), 0);
    auto states = panel.initial_states;
    double cash = config.initial_capital;
    double previous_equity = config.initial_capital;
    double cost_rate = config.cost_bps_per_side / 10000;
    std::size_t next_target = 0;
    for (std::size_t day = 0; day < panel.observations.size(); ++day) {
        const auto& session = panel.sessions[day + 1];
        try {
            std::vector<double> cash_terms{cash};
            for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                const auto& cell = panel.observations[day][asset];
                if (cell.settlement_factor.has_value()) {
                    double proceeds = exposures[asset] * *cell.settlement_factor;
                    require(std::isfinite(proceeds), "Nonfinite settlement proceeds");
                    result.settlements.push_back({session, panel.assets[asset], exposures[asset],
                                                 *cell.settlement_factor, proceeds, cell.source_ref});
                    cash_terms.push_back(proceeds);
                    exposures[asset] = 0;
                } else if (cell.total_return.has_value()) {
                    exposures[asset] *= 1 + *cell.total_return;
                } else {
                    require(exposures[asset] == 0, "Unavailable interval has nonzero exposure");
                }
                states[asset] = cell.state;
                if (cell.state == "prelisting" || cell.state == "settled") {
                    require(exposures[asset] == 0, "Inactive asset has nonzero exposure");
                }
            }
            cash = sum(cash_terms);
            auto terms = exposures;
            terms.push_back(cash);
            double pre_equity = sum(terms);
            check_lifecycle_state(exposures, cash, pre_equity);
            double post_equity = pre_equity;
            double costs = 0;
            double gross_notional = 0;
            if (next_target < targets.size() && targets[next_target].signal_index == day) {
                const auto& target = targets[next_target];
                if (pre_equity == 0) {
                    for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                        result.trades.push_back({panel.sessions[target.signal_index], session,
                            panel.assets[asset], 0, 0, 0, 0, "bankrupt_cancelled"});
                    }
                } else {
                    for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                        require(target.weights[asset] == 0 || states[asset] == "active",
                                "Positive target requires active asset at execution close");
                    }
                    double fraction = solve_fraction(exposures, pre_equity, target.weights, cost_rate);
                    double solved_equity = fraction * pre_equity;
                    std::vector<double> fees;
                    std::vector<double> notionals;
                    std::vector<double> trade_cash_terms{cash};
                    for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                        double before = exposures[asset];
                        double after = target.weights[asset] * solved_equity;
                        double trade = after - before;
                        require(states[asset] != "suspended" || trade == 0,
                                "Target would trade a suspended asset");
                        double fee = cost_rate * std::abs(trade);
                        exposures[asset] = after;
                        fees.push_back(fee);
                        notionals.push_back(std::abs(trade));
                        trade_cash_terms.push_back(-trade);
                        trade_cash_terms.push_back(-fee);
                        result.trades.push_back({panel.sessions[target.signal_index], session,
                            panel.assets[asset], before, after, trade, fee, "filled"});
                    }
                    costs = sum(fees);
                    gross_notional = sum(notionals);
                    post_equity = pre_equity - costs;
                    // The solved target budget defines residual cash. This gives
                    // exactly zero for an exact unit budget, even after fees.
                    cash = (1 - sum(target.weights)) * solved_equity;
                    // Root uncertainty scales with pre-trade equity, even when
                    // an exact unit budget represents zero residual cash.
                    double actual_cash = sum(trade_cash_terms);
                    double cash_tolerance = 1e-8 + 1e-10 * std::max(std::abs(cash), std::abs(actual_cash));
                    cash_tolerance += 2 * root_tolerance * pre_equity;
                    require(std::isfinite(cash) && std::isfinite(actual_cash) &&
                                std::abs(cash - actual_cash) <= cash_tolerance,
                            "Target budget versus cash flows: currency reconciliation failed");
                    close(solved_equity, post_equity, "Self-financing fee equation");
                    check_lifecycle_state(exposures, cash, post_equity);
                    for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                        require(std::abs(exposures[asset] / post_equity - target.weights[asset]) <=
                                    weight_tolerance, "Post-trade weight differs from target");
                    }
                }
                ++next_target;
            }
            double net_return = previous_equity == 0 ? 0 : post_equity / previous_equity - 1;
            require(std::isfinite(net_return), "Nonfinite net return");
            close(post_equity, pre_equity - costs, "Equity less fees");
            check_lifecycle_state(exposures, cash, post_equity);
            result.equity.push_back({session, pre_equity, costs, post_equity,
                                     net_return, gross_notional, cash});
            for (std::size_t asset = 0; asset < exposures.size(); ++asset) {
                double weight = post_equity == 0 ? 0 : exposures[asset] / post_equity;
                result.holdings.push_back({session, panel.assets[asset], exposures[asset], weight});
            }
            previous_equity = post_equity;
        } catch (const std::exception& error) {
            throw std::runtime_error("Session " + session + ": " + error.what());
        }
    }
    require(next_target == targets.size(), "Unexecuted target remains");
    return result;
}
}  // namespace portfolio

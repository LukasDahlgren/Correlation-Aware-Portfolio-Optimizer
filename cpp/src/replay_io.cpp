#include "portfolio/replay_io.hpp"

#include "json.hpp"
#include "picosha2.h"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iterator>
#include <locale>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>

namespace portfolio {
namespace {
using Json = nlohmann::json;
namespace fs = std::filesystem;

void require(bool condition, const std::string& message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

std::string read(const fs::path& path) {
    require(fs::is_regular_file(path) && fs::file_size(path) <= 64 * 1024 * 1024,
            "Missing, nonregular or oversized file: " + path.string());
    std::ifstream stream(path, std::ios::binary);
    require(stream.is_open(), "Cannot open " + path.string());
    std::string result{std::istreambuf_iterator<char>(stream), {}};
    require(!stream.bad(), "Cannot read " + path.string());
    return result;
}

void write(const fs::path& path, const std::string& contents) {
    std::ofstream stream(path, std::ios::binary);
    stream.exceptions(std::ios::badbit | std::ios::failbit);
    stream << contents;
    stream.close();
}

std::string hash(const std::string& contents) {
    return picosha2::hash256_hex_string(contents);
}

bool is_digest(const Json& value) {
    if (!value.is_string()) {
        return false;
    }
    const auto text = value.get<std::string>();
    return text.size() == 64 && text.find_first_not_of("0123456789abcdef") == std::string::npos;
}

Json parse_json(const std::string& contents) {
    // nlohmann normally keeps the last duplicate value; the contract rejects it.
    std::vector<std::set<std::string>> keys;
    auto callback = [&](int, Json::parse_event_t event, Json& parsed) {
        if (event == Json::parse_event_t::object_start) {
            keys.emplace_back();
        } else if (event == Json::parse_event_t::key) {
            require(keys.back().insert(parsed.get<std::string>()).second,
                    "Duplicate JSON key");
        } else if (event == Json::parse_event_t::object_end) {
            keys.pop_back();
        }
        return true;
    };
    return Json::parse(contents, callback);
}

void fields(const Json& value, const std::set<std::string>& expected) {
    require(value.is_object() && value.size() == expected.size(), "Unexpected JSON fields");
    for (const auto& name : expected) {
        require(value.contains(name), "Missing field: " + name);
    }
}

double number(const Json& value) {
    require(value.is_number(), "Expected a real JSON number");
    double result = value.get<double>();
    require(std::isfinite(result), "Expected finite number");
    return result;
}

bool valid_date(const std::string& text) {
    if (text.size() != 10 || text[4] != '-' || text[7] != '-') {
        return false;
    }
    for (std::size_t index = 0; index < text.size(); ++index) {
        if (index != 4 && index != 7 && (text[index] < '0' || text[index] > '9')) {
            return false;
        }
    }
    int year = std::stoi(text.substr(0, 4));
    int month = std::stoi(text.substr(5, 2));
    int day = std::stoi(text.substr(8, 2));
    if (year < 1 || month < 1 || month > 12) {
        return false;
    }
    int days[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    if (year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)) {
        days[1] = 29;
    }
    return day >= 1 && day <= days[month - 1];
}

std::vector<std::vector<std::string>> csv(const std::string& text) {
    require(!text.empty(), "Empty CSV");
    std::vector<std::vector<std::string>> rows;
    std::vector<std::string> row;
    std::string field;
    bool quoted = false;
    bool after_quote = false;
    for (std::size_t index = 0; index < text.size(); ++index) {
        char value = text[index];
        if (quoted) {
            if (value == '"') {
                if (index + 1 < text.size() && text[index + 1] == '"') {
                    field.push_back('"');
                    ++index;
                } else {
                    quoted = false;
                    after_quote = true;
                }
            } else {
                require(value != '\r' && value != '\n', "Embedded newline in CSV field");
                field.push_back(value);
            }
        } else if (value == ',' || value == '\n' || value == '\r') {
            row.push_back(field);
            field.clear();
            after_quote = false;
            if (value != ',') {
                if (value == '\r') {
                    require(index + 1 < text.size() && text[index + 1] == '\n',
                            "CSV requires LF or CRLF");
                    ++index;
                }
                rows.push_back(row);
                row.clear();
            }
        } else if (value == '"' && field.empty() && !after_quote) {
            quoted = true;
        } else {
            require(!after_quote && value != '"' && value != '\0', "Malformed CSV quoting");
            field.push_back(value);
        }
    }
    require(!quoted, "Unterminated CSV quote");
    if (!field.empty() || !row.empty() || after_quote) {
        row.push_back(field);
        rows.push_back(row);
    }
    return rows;
}

double decimal(const std::string& value) {
    // Classic locale, whole-field consumption, and no whitespace/NaN/Infinity.
    require(!value.empty() && value.find_first_of(" \t\r\n") == std::string::npos,
            "Invalid CSV number");
    std::istringstream stream(value);
    stream.imbue(std::locale::classic());
    double result = 0;
    stream >> std::noskipws >> result;
    require(!stream.fail() && stream.eof() && std::isfinite(result), "Invalid CSV number");
    return result;
}

std::string quote(const std::string& value) {
    if (value.find_first_of(",\"") == std::string::npos) {
        return value;
    }
    std::string output = "\"";
    for (char character : value) {
        if (character == '"') {
            output.push_back('"');
        }
        output.push_back(character);
    }
    return output + '"';
}

std::ostringstream output_stream() {
    std::ostringstream stream;
    stream.imbue(std::locale::classic());
    stream << std::setprecision(17);
    return stream;
}

Json write_ledgers(const fs::path& output, const SimulationResult& result) {
    auto equity = output_stream();
    equity << "session,equity_before_trades,costs,equity_after_trades,net_daily_return,"
              "gross_traded_notional,cash\n";
    for (const auto& row : result.equity) {
        equity << row.session << ',' << row.equity_before_trades << ',' << row.costs
               << ',' << row.equity_after_trades << ',' << row.net_daily_return << ','
               << row.gross_traded_notional << ',' << row.cash << '\n';
    }
    auto holdings = output_stream();
    holdings << "session,asset_id,exposure,weight\n";
    for (const auto& row : result.holdings) {
        holdings << row.session << ',' << quote(row.asset_id) << ',' << row.exposure
                 << ',' << row.weight << '\n';
    }
    auto trades = output_stream();
    trades << "signal_session,execution_session,asset_id,pre_exposure,post_exposure,"
              "signed_traded_notional,allocated_cost\n";
    for (const auto& row : result.trades) {
        trades << row.signal_session << ',' << row.execution_session << ',' << quote(row.asset_id)
               << ',' << row.pre_exposure << ',' << row.post_exposure << ','
               << row.signed_traded_notional << ',' << row.allocated_cost << '\n';
    }
    Json hashes = Json::object();
    const std::map<std::string, std::string> files{
        {"equity.csv", equity.str()}, {"holdings.csv", holdings.str()}, {"trades.csv", trades.str()}};
    for (const auto& [name, bytes] : files) {
        write(output / name, bytes);
        hashes[name] = hash(bytes);
    }
    return hashes;
}
}  // namespace

void replay_request(const fs::path& request_path, const fs::path& output) {
    require(fs::create_directory(output), "Output directory already exists: " + output.string());
    Json status{{"schema_version", 1}, {"kind", "portfolio-replay-result"},
                {"success", false}, {"error", nullptr}, {"error_code", nullptr},
                {"processed_sessions", 0},
                {"request_sha256", nullptr}, {"run_id", nullptr},
                {"source_manifest_sha256", nullptr}, {"sha256", Json::object()},
                {"engine_version", PORTFOLIO_VERSION}, {"compiler", PORTFOLIO_COMPILER},
                {"build_type", PORTFOLIO_BUILD_TYPE},
                {"engine_source_sha256", PORTFOLIO_SOURCE_SHA256}};
    std::string phase = "input_validation";
    try {
        auto request_bytes = read(request_path);
        status["request_sha256"] = hash(request_bytes);
        Json request = parse_json(request_bytes);
        fields(request, {"schema_version", "kind", "run_id", "assets", "sessions",
                         "initial_capital", "cost_bps_per_side", "max_weight",
                         "calendar", "source_manifest_sha256", "source_configuration_sha256",
                         "sha256"});
        require(request["schema_version"].is_number_integer() &&
                    request["schema_version"] == 1 && request["kind"] == "portfolio-replay-request",
                "Unsupported replay request schema/kind");
        require(request["run_id"].is_string() && !request["run_id"].get<std::string>().empty(),
                "Invalid run ID");
        require(request["calendar"].is_string() && !request["calendar"].get<std::string>().empty(),
                "Invalid calendar label");
        status["run_id"] = request["run_id"];
        require(is_digest(request["source_manifest_sha256"]) &&
                    is_digest(request["source_configuration_sha256"]), "Invalid source digest");
        status["source_manifest_sha256"] = request["source_manifest_sha256"];
        fields(request["sha256"], {"returns.csv", "targets.csv", "bundle-manifest.json"});
        auto root = fs::canonical(request_path).parent_path();
        std::map<std::string, std::string> files;
        for (const auto& [name, checksum] : request["sha256"].items()) {
            require(is_digest(checksum), "Invalid input checksum");
            auto path = root / name;
            require(fs::canonical(path).parent_path() == root, "Input path escapes request directory");
            files[name] = read(path);
            require(hash(files[name]) == checksum, "Input checksum mismatch: " + name);
        }
        require(hash(files.at("bundle-manifest.json")) == request["source_manifest_sha256"],
                "Source manifest checksum mismatch");
        ReturnPanel panel;
        panel.assets = request["assets"].get<std::vector<std::string>>();
        panel.sessions = request["sessions"].get<std::vector<std::string>>();
        require(panel.sessions.size() >= 2, "Incomplete session calendar");
        for (const auto& session : panel.sessions) {
            require(valid_date(session), "Invalid ISO session: " + session);
        }
        auto rows = csv(files.at("returns.csv"));
        auto header = panel.assets;
        header.insert(header.begin(), "session");
        require(rows.front() == header && rows.size() == panel.sessions.size(),
                "Return header or session count mismatch");
        for (std::size_t index = 1; index < rows.size(); ++index) {
            require(rows[index].size() == header.size() && rows[index][0] == panel.sessions[index],
                    "Return asset/session order mismatch");
            std::vector<double> values;
            for (std::size_t asset = 1; asset < header.size(); ++asset) {
                values.push_back(decimal(rows[index][asset]));
            }
            panel.values.push_back(values);
        }
        rows = csv(files.at("targets.csv"));
        require(rows.front() == std::vector<std::string>{"signal_session", "asset_id", "target_weight"},
                "Invalid target header");
        require(!panel.assets.empty() && (rows.size() - 1) % panel.assets.size() == 0,
                "Incomplete target groups");
        std::vector<Target> targets;
        for (std::size_t start = 1; start < rows.size(); start += panel.assets.size()) {
            require(rows[start].size() == 3, "Malformed target row");
            const auto& signal = rows[start][0];
            auto position = std::find(panel.sessions.begin(), panel.sessions.end(), signal);
            require(position != panel.sessions.end(), "Unknown signal session");
            Target target{static_cast<std::size_t>(position - panel.sessions.begin()), {}};
            for (std::size_t asset = 0; asset < panel.assets.size(); ++asset) {
                const auto& row = rows[start + asset];
                require(row.size() == 3 && row[0] == signal && row[1] == panel.assets[asset],
                        "Target asset/signal order mismatch");
                target.weights.push_back(decimal(row[2]));
            }
            targets.push_back(target);
        }
        SimulationConfig config{number(request["initial_capital"]),
                                number(request["cost_bps_per_side"]), number(request["max_weight"])};
        phase = "accounting";
        auto result = run_backtest(panel, targets, config);
        phase = "output_io";
        status["sha256"] = write_ledgers(output, result);
        status["processed_sessions"] = result.equity.size();
        status["success"] = true;
        write(output / "status.json", status.dump(2) + '\n');
    } catch (const std::exception& error) {
        status["success"] = false;
        status["error"] = error.what();
        status["error_code"] = phase;
        status["sha256"] = Json::object();
        write(output / "status.json", status.dump(2) + '\n');
        throw;
    }
}
}  // namespace portfolio

#include <iostream>
#include <string_view>

#include "portfolio/replay_io.hpp"

int main(int argc, char* argv[]) {
    if (argc == 2 && std::string_view(argv[1]) == "--version") {
        std::cout << "portfolio_sim " << PORTFOLIO_VERSION << '\n';
        return 0;
    }

    if (argc == 1 || (argc == 2 && std::string_view(argv[1]) == "--help")) {
        std::cout << "Usage: portfolio_sim [--help | --version]\n"
                  << "       portfolio_sim --request replay-request.json --output NEW_DIRECTORY\n"
                  << "Use portfolio-lab replay to validate a run bundle and invoke this engine.\n";
        return 0;
    }

    if (argc == 5 && std::string_view(argv[1]) == "--request" &&
        std::string_view(argv[3]) == "--output") {
        try {
            portfolio::replay_request(argv[2], argv[4]);
            return 0;
        } catch (const std::exception& error) {
            std::cerr << "Replay failed: " << error.what() << '\n';
            return 1;
        }
    }
    std::cerr << "Unsupported arguments. Use --help for available options.\n";
    return 1;
}

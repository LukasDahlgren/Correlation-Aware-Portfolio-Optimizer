#include <iostream>
#include <string_view>

int main(int argc, char* argv[]) {
    if (argc == 2 && std::string_view(argv[1]) == "--version") {
        std::cout << "portfolio_sim " << PORTFOLIO_VERSION << '\n';
        return 0;
    }

    if (argc == 1 || (argc == 2 && std::string_view(argv[1]) == "--help")) {
        std::cout << "Usage: portfolio_sim [--help | --version]\n"
                  << "Build scaffold only; simulation is not implemented yet.\n";
        return 0;
    }

    std::cerr << "Unsupported arguments. Use --help for available options.\n";
    return 1;
}

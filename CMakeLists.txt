cmake_minimum_required(VERSION 3.20)

project(portfolio_sim VERSION 0.1.0 LANGUAGES CXX)

add_executable(portfolio_sim cpp/src/main.cpp)
target_compile_features(portfolio_sim PRIVATE cxx_std_17)
set_target_properties(portfolio_sim PROPERTIES CXX_EXTENSIONS OFF)
target_compile_definitions(portfolio_sim PRIVATE PORTFOLIO_VERSION="${PROJECT_VERSION}")

if(MSVC)
    target_compile_options(portfolio_sim PRIVATE /W4)
else()
    target_compile_options(portfolio_sim PRIVATE -Wall -Wextra -Wpedantic)
endif()

include(CTest)
if(BUILD_TESTING)
    add_test(NAME cli_version COMMAND portfolio_sim --version)
    set_tests_properties(cli_version PROPERTIES
        PASS_REGULAR_EXPRESSION "portfolio_sim ${PROJECT_VERSION}")
endif()

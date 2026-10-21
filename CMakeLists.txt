cmake_minimum_required(VERSION 3.20)

project(portfolio_sim VERSION 0.1.0 LANGUAGES CXX)

option(PORTFOLIO_SANITIZERS "Enable address and undefined-behavior sanitizers" OFF)

# Hash the complete engine sources, vendored dependencies and build recipe.
file(GLOB_RECURSE ENGINE_SOURCES CONFIGURE_DEPENDS
    cpp/src/*.cpp cpp/include/*.hpp cpp/third_party/*)
list(APPEND ENGINE_SOURCES "${CMAKE_CURRENT_SOURCE_DIR}/CMakeLists.txt")
list(SORT ENGINE_SOURCES)
set(ENGINE_INVENTORY "")
foreach(SOURCE IN LISTS ENGINE_SOURCES)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${SOURCE}")
    file(SHA256 "${SOURCE}" SOURCE_DIGEST)
    file(RELATIVE_PATH SOURCE_NAME "${CMAKE_CURRENT_SOURCE_DIR}" "${SOURCE}")
    string(APPEND ENGINE_INVENTORY "${SOURCE_NAME}:${SOURCE_DIGEST}\n")
endforeach()
string(SHA256 ENGINE_DIGEST "${ENGINE_INVENTORY}")

add_library(portfolio_replay cpp/src/replay.cpp)
target_include_directories(portfolio_replay PUBLIC cpp/include)
target_compile_features(portfolio_replay PUBLIC cxx_std_17)
add_executable(portfolio_sim cpp/src/main.cpp cpp/src/replay_io.cpp)
target_link_libraries(portfolio_sim PRIVATE portfolio_replay)
target_include_directories(portfolio_sim SYSTEM PRIVATE cpp/third_party)
target_compile_definitions(portfolio_sim PRIVATE
    PORTFOLIO_VERSION="${PROJECT_VERSION}"
    PORTFOLIO_COMPILER="${CMAKE_CXX_COMPILER_ID}-${CMAKE_CXX_COMPILER_VERSION}"
    PORTFOLIO_BUILD_TYPE="${CMAKE_BUILD_TYPE}"
    PORTFOLIO_SOURCE_SHA256="${ENGINE_DIGEST}")

foreach(TARGET portfolio_replay portfolio_sim)
    set_target_properties(${TARGET} PROPERTIES CXX_EXTENSIONS OFF)
    if(MSVC)
        target_compile_options(${TARGET} PRIVATE /W4)
    else()
        target_compile_options(${TARGET} PRIVATE -Wall -Wextra -Wpedantic)
        if(PORTFOLIO_SANITIZERS)
            target_compile_options(${TARGET} PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer)
            target_link_options(${TARGET} PUBLIC -fsanitize=address,undefined)
        endif()
    endif()
endforeach()

include(CTest)
if(BUILD_TESTING)
    add_executable(replay_tests cpp/tests/replay_tests.cpp)
    target_link_libraries(replay_tests PRIVATE portfolio_replay)
    add_test(NAME replay_accounting COMMAND replay_tests)
    add_test(NAME cli_version COMMAND portfolio_sim --version)
    set_tests_properties(cli_version PROPERTIES
        PASS_REGULAR_EXPRESSION "portfolio_sim ${PROJECT_VERSION}")
endif()

#pragma once

#include "portfolio/replay.hpp"

#include <filesystem>
#include <string>

namespace portfolio {
// Creates a new result directory, leaves a structured failure there on error,
// and never touches an existing output directory. Throws on failure.
void replay_request(const std::filesystem::path& request,
                    const std::filesystem::path& output);
}  // namespace portfolio

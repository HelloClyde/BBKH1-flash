#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace gnash {
namespace h1 {

class SidecarSession {
public:
    explicit SidecarSession(const char* nativeMoviePath);
    ~SidecarSession();
    SidecarSession(const SidecarSession&) = delete;
    SidecarSession& operator=(const SidecarSession&) = delete;
};

bool readSidecarObject(const std::string& key, std::vector<std::uint8_t>& data);
bool writeSidecarObject(const std::string& key, const std::uint8_t* header, std::size_t headerSize,
                        const std::uint8_t* body, std::size_t bodySize);
bool clearSidecarObject(const std::string& key);

}
}

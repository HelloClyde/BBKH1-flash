// One portable .sav beside each SWF, containing its named SharedObjects.
// GPL-3.0-or-later.
#pragma once
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace flash {
std::string sidecar_path(const std::string& nativeSWF);
class SaveArchive {
public:
    static constexpr size_t limit=8*1024*1024;
    using Bytes=std::vector<uint8_t>;
    std::map<std::string,Bytes> objects;
    bool decode(const Bytes& input);
    bool encode(Bytes& output)const;
};
}

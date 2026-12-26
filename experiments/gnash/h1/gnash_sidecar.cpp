#include "gnash_sidecar.h"
#include "../../../player/save_archive.h"
#include "h1_filesystem.h"
#include <cstdio>
#include <cstring>
#include <memory>

namespace gnash {
namespace h1 {
namespace {
using Archive = flash::SaveArchive;
enum class FileState { missing, valid, invalid };

// The H1/Y100 V1.41 native filesystem exposes a same-volume, no-overwrite move.
bool moveFile(const std::string& from, const std::string& to)
{
    const auto fs = h1_runtime_table(H1_RUNTIME_FS_TABLE_SLOT);
    const auto move = reinterpret_cast<int(*)(const char*, const char*)>(
        h1_runtime_entry(fs, 0x28));
    return move && move(from.c_str(), to.c_str()) == 0;
}

bool fileMissing()
{
    constexpr unsigned fileNotFound = 0x12;
    return *reinterpret_cast<volatile const std::uint32_t*>(0x8057aefcu) == fileNotFound;
}

FileState inspect(const std::string& path, Archive* archive = nullptr)
{
    h1_file* file = h1_fopen(path.c_str(), "rb");
    if (!file) return fileMissing() ? FileState::missing : FileState::invalid;
    const int length = h1_fseek(file, 0, H1_SEEK_END);
    if (length < 16 || static_cast<std::size_t>(length) > Archive::limit ||
            h1_fseek(file, 0, H1_SEEK_SET) != 0) {
        h1_fclose(file);
        return FileState::invalid;
    }
    Archive::Bytes bytes;
    try {
        bytes.resize(length);
    } catch (...) {
        h1_fclose(file);
        throw;
    }
    const bool read = h1_fread(bytes.data(), 1, bytes.size(), file) == bytes.size();
    if (h1_fclose(file) != 0 || !read) return FileState::invalid;
    Archive temporary;
    return (archive ? *archive : temporary).decode(bytes) ? FileState::valid : FileState::invalid;
}

bool matches(const std::string& path, const Archive::Bytes& wanted)
{
    auto* file = h1_fopen(path.c_str(), "rb");
    if (!file) return false;
    std::uint8_t buffer[512];
    bool equal = true;
    for (std::size_t at = 0; at < wanted.size() && equal;) {
        std::size_t count = wanted.size() - at;
        if (count > sizeof(buffer)) count = sizeof(buffer);
        equal = h1_fread(buffer, 1, count, file) == count &&
            std::memcmp(buffer, wanted.data() + at, count) == 0;
        at += count;
    }
    equal = equal && h1_fread(buffer, 1, 1, file) == 0;
    return h1_fclose(file) == 0 && equal;
}

struct Store {
    explicit Store(const char* nativeMoviePath)
        : path(flash::sidecar_path(nativeMoviePath)), staged(path + ".gnash-new"),
          backup(path + ".gnash-old") {}

    bool load()
    {
        if (loaded) return true;
        archive.objects.clear();
        const auto state = inspect(path, &archive);
        if (state == FileState::invalid) return false;
        if (state == FileState::missing) {
            const auto previous = inspect(backup, &archive);
            if (previous == FileState::invalid) return false;
            if (previous == FileState::valid && !moveFile(backup, path)) return false;
            exists = previous == FileState::valid;
        } else {
            exists = true;
        }
        loaded = true;
        return true;
    }

    bool commit()
    {
        Archive::Bytes bytes;
        if (!archive.encode(bytes)) return false;
        const auto oldBackup = inspect(backup);
        if (oldBackup == FileState::invalid || (oldBackup == FileState::valid &&
                (!exists || h1_remove(backup.c_str()) != 0))) return false;

        auto* file = h1_fopen(staged.c_str(), "wb");
        if (!file) return false;
        const bool wrote = h1_fwrite(bytes.data(), 1, bytes.size(), file) == bytes.size();
        if (h1_fclose(file) != 0 || !wrote || !matches(staged, bytes)) {
            h1_remove(staged.c_str());
            return false;
        }
        if (exists && !moveFile(path, backup)) return false;
        if (!moveFile(staged, path)) {
            if (exists && inspect(path) == FileState::missing) moveFile(backup, path);
            return false;
        }
        if (exists) h1_remove(backup.c_str());
        exists = true;
        return true;
    }

    bool persistChange()
    {
        loaded = false;
        if (!commit()) return false;
        loaded = true;
        return true;
    }

    std::string path, staged, backup;
    Archive archive;
    bool loaded = false;
    bool exists = false;
};

std::unique_ptr<Store> store;
}

SidecarSession::SidecarSession(const char* path)
{
    store.reset(new Store(path));
}

SidecarSession::~SidecarSession()
{
    store.reset();
}

bool readSidecarObject(const std::string& key, Archive::Bytes& data)
{
    if (!store || !store->load()) return false;
    const auto entry = store->archive.objects.find(key);
    if (entry == store->archive.objects.end()) return false;
    data = entry->second;
    return true;
}

bool writeSidecarObject(const std::string& key, const std::uint8_t* header, std::size_t headerSize,
                        const std::uint8_t* body, std::size_t bodySize)
{
    if (!store || !store->load() || headerSize > Archive::limit ||
            bodySize > Archive::limit - headerSize) return false;
    Archive::Bytes value;
    value.reserve(headerSize + bodySize);
    value.insert(value.end(), header, header + headerSize);
    value.insert(value.end(), body, body + bodySize);
    auto& entry = store->archive.objects[key];
    if (entry == value) return true;
    entry.swap(value);
    return store->persistChange();
}

bool clearSidecarObject(const std::string& key)
{
    if (!store || !store->load()) return false;
    return !store->archive.objects.erase(key) || store->persistChange();
}

}
}

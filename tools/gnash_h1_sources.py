"""Adapt pinned Gnash sources to the H1 runtime during extraction."""
from pathlib import PurePosixPath

THREAD_TYPES = {
    "std::condition_variable": "gnash::h1::Condition",
    "std::this_thread::get_id": "gnash::h1::current_thread",
    "std::thread": "gnash::h1::Thread",
    "std::mutex": "gnash::h1::Mutex",
}


def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"Unexpected pinned source near {before[:90]!r}")
    return text.replace(before, after)


def cache_property_lookup(name, text):
    if name.suffix == ".h":
        text = '#include <cstdint>\n' + text
        return replace_once(text, "    as_object& _owner;", """    as_object& _owner;
    std::uint32_t _lookupGeneration;""")

    text = replace_once(text, "namespace gnash {\n\nnamespace {", """extern "C" {
// 0 bypasses lookup caching; 2 also records hits and misses.
volatile std::uint32_t gnash_property_lookup_mode = 1;
volatile std::uint32_t gnash_property_lookup_profile[2] = {};
}

namespace gnash {

namespace {

struct PropertyLookup {
    std::uint32_t generation;
    string_table::key name;
    Property* property;
    bool caseless;
};

constexpr unsigned propertyLookups = 1024;
PropertyLookup propertyLookupCache[propertyLookups] = {};
std::uint32_t propertyGeneration = 0;

std::uint32_t newPropertyGeneration()
{
    // Never reuse a generation, even if the allocator reuses a list address.
    return propertyGeneration == UINT32_MAX ? 0 : ++propertyGeneration;
}""")
    text = replace_once(text, "    _owner(obj)\n{\n}", """    _owner(obj),
    _lookupGeneration(newPropertyGeneration())
{}""")
    # Mutations that can change the indexed node or its name invalidate both
    # cached hits and misses. Existing value and flag updates keep the node.
    for operation, count in (("push_back(a)", 5), ("replace(found, a)", 2),
                             ("erase(found)", 1), ("clear()", 1)):
        needle = "_props." + operation + ";"
        if text.count(needle) != count:
            raise ValueError(f"Unexpected PropertyList mutations near {operation}")
        for indent in ("\t\t", "\t"):
            line = "\n" + indent
            text = text.replace(line + needle, line + "_lookupGeneration = newPropertyGeneration();" + line + needle)

    return replace_once(text, """#endif // GNASH_STATS_PROPERTY_LOOKUPS
\titerator found = iterator_find(_props, uri, getVM(_owner));
\tif (found == _props.end()) return nullptr;
\treturn const_cast<Property*>(&(*found));""", """#endif // GNASH_STATS_PROPERTY_LOOKUPS
    auto& vm = getVM(_owner);
    const auto find = [&]() -> Property* {
        const auto found = iterator_find(_props, uri, vm);
        return found == _props.end() ? nullptr : const_cast<Property*>(&*found);
    };
    const auto mode = gnash_property_lookup_mode;
    if (!mode || !_lookupGeneration) return find();

    const bool caseless = vm.getSWFVersion() < 7;
    const auto name = getName(uri);
    const auto bucket = (static_cast<std::uint32_t>(name) * 2654435761u) >> 22;
    const auto owner = reinterpret_cast<std::uintptr_t>(this) >> 4;
    auto& cached = propertyLookupCache[(owner ^ bucket) & (propertyLookups - 1)];
    if (cached.generation == _lookupGeneration && cached.name == name && cached.caseless == caseless) {
        if (mode == 2) ++gnash_property_lookup_profile[0];
        return cached.property;
    }

    if (mode == 2) ++gnash_property_lookup_profile[1];
    auto* property = find();
    cached = {_lookupGeneration, name, property, caseless};
    return property;""")


def update_timeline(name, text):
    if name.suffix == ".h":
        text = '#include "frame_timeline.h"\n' + text
        return replace_once(text, """    // delay between movie advancement, in milliseconds
    size_t _movieAdvancementDelay;

    // time of last movie advancement, in milliseconds
    size_t _lastMovieAdvancement;""", "    h1::FrameTimeline _movieTimeline;")
    text = replace_once(text, """    _movieAdvancementDelay(83), // ~12 fps by default
    _lastMovieAdvancement(0),""", "    _movieTimeline(),")
    text = replace_once(text, """    float fps = md->get_frame_rate();
    _movieAdvancementDelay = static_cast<int>(1000/fps);

    _lastMovieAdvancement = _vm.getTime();""", """    const float fps = md->get_frame_rate();
    const auto rate = fps >= 0.0f && fps < 256.0f ?
        static_cast<std::uint32_t>(fps * 256.0f) : 0u;
    _movieTimeline.reset(_vm.getTime(), rate);""")
    text = replace_once(text, """    // We can't actually rely on now being later than _lastMovieAdvancement,
    // so we will have to check. Otherwise we risk elapsed being
    // contructed from a negative value.
    const size_t now = std::max<size_t>(_vm.getTime(), _lastMovieAdvancement);""",
        "    const std::uint32_t now = _vm.getTime();")
    text = replace_once(text, "                    _lastMovieAdvancement = now;",
                        "                    _movieTimeline.resync(now);")
    text = replace_once(text, """            const size_t elapsed = now - _lastMovieAdvancement;
            if (elapsed >= _movieAdvancementDelay) {
                advanced = true;
                advanceMovie();
                _lastMovieAdvancement = now;""", """            if (_movieTimeline.take(now)) {
                advanced = true;
                advanceMovie();""")
    return replace_once(text, """    unsigned int now = _vm.getTime();
    const int elapsed = now - _lastMovieAdvancement;
    return _movieAdvancementDelay - elapsed;""", """    return _movieTimeline.remaining(_vm.getTime(), gnash_minimum_logic_spacing != 0);""")


def snapshot_key_listeners(text):
    text = '''#include <cstdint>
#include <vector>
extern "C" {
volatile std::uint32_t gnash_key_snapshot_mode = 1;
volatile std::uint32_t gnash_key_snapshot_counts[2] = {};
}
''' + text
    start = text.index("movie_root::keyEvent(key::code k, bool down)")
    end = text.index("movie_root::mouseWheel", start)
    section = text[start:end]
    clips = section.index("    LiveChars copy = _liveChars;")
    after_clips = section.index("    tracePhase(0);", clips)
    section = section[:clips] + """    const auto snapshotMode = gnash_key_snapshot_mode;
    const auto notifyClips = [&](const auto& snapshot) {
        for (MovieClip* ch : snapshot) {
            if (ch->unloaded()) continue;
            if (down) {
                ch->notifyEvent(event_id(event_id::KEY_DOWN, key::INVALID));
                ch->notifyEvent(event_id(event_id::KEY_PRESS, k));
            } else {
                ch->notifyEvent(event_id(event_id::KEY_UP, key::INVALID));
            }
        }
    };
    // Callbacks may replace or remove listeners. Keep a separate ordered
    // snapshot for each dispatch, including when a callback reenters here.
    if (snapshotMode) {
        const std::vector<MovieClip*> snapshot(_liveChars.begin(), _liveChars.end());
        if (snapshotMode == 2) gnash_key_snapshot_counts[0] += snapshot.size();
        notifyClips(snapshot);
    } else {
        const LiveChars snapshot = _liveChars;
        notifyClips(snapshot);
    }

""" + section[after_clips:]
    section = replace_once(section, """        ButtonListeners copy = _buttonListeners;
        for (Button* button : copy) {
            if (!button->unloaded()) {
                button->keyPress(k);
            }
        }""", """        const auto notifyButtons = [&](const auto& snapshot) {
            for (Button* button : snapshot) {
                if (!button->unloaded()) button->keyPress(k);
            }
        };
        if (snapshotMode) {
            const std::vector<Button*> snapshot(_buttonListeners.begin(), _buttonListeners.end());
            if (snapshotMode == 2) gnash_key_snapshot_counts[1] += snapshot.size();
            notifyButtons(snapshot);
        } else {
            const ButtonListeners snapshot = _buttonListeners;
            notifyButtons(snapshot);
        }""")
    return text[:start] + section + text[end:]


def profile_movie_advance(text):
    text = """#include "raster_profile.h"
extern "C" {
volatile std::uint32_t gnash_vm_profile[12] = {};
volatile std::uint32_t gnash_vm_peak[12] = {};
}
namespace {
enum VmMetric {
    advanceCalls, advanceTicks, idleCalls, idleTicks, movieFrames,
    mouseDragTicks, liveCharsTicks, loaderTicks, actionTicks, cleanupTicks,
    callbackTicks, timerTicks
};

void recordVmPeak(VmMetric metric, std::uint32_t ticks)
{
    if (ticks > gnash_vm_peak[metric]) gnash_vm_peak[metric] = ticks;
}

class VmPhase {
public:
    explicit VmPhase(VmMetric metric)
        : metric_(metric), active_(gnash::h1::gnash_detail_timing != 0),
          start_(active_ ? gnash::h1::rasterTicks() : 0) {}
    ~VmPhase()
    {
        if (!active_) return;
        const auto elapsed = gnash::h1::rasterTicks() - start_;
        gnash_vm_profile[metric_] += elapsed;
        recordVmPeak(metric_, elapsed);
    }
private:
    const VmMetric metric_;
    const bool active_;
    const std::uint32_t start_;
};
}

""" + text
    start = text.index("movie_root::advance()")
    end = text.index("movie_root::timeToNextFrame() const", start)
    section = text[start:end]
    section = replace_once(section, """    const std::uint32_t now = _vm.getTime();""",
        """    const bool timing = h1::gnash_detail_timing != 0;
    const auto started = timing ? h1::rasterTicks() : 0;
    const std::uint32_t now = _vm.getTime();""")
    section = replace_once(section, """    return advanced;""", """    const auto elapsed = timing ? h1::rasterTicks() - started : 0;
    ++gnash_vm_profile[advanceCalls];
    if (!advanced) ++gnash_vm_profile[idleCalls];
    if (timing) {
        gnash_vm_profile[advanceTicks] += elapsed;
        recordVmPeak(advanceTicks, elapsed);
        if (!advanced) gnash_vm_profile[idleTicks] += elapsed;
    }
    return advanced;""")
    section = replace_once(section, """    // Do mouse drag, if needed""",
        """    ++gnash_vm_profile[movieFrames];
    // Do mouse drag, if needed""")
    phases = (
        (8, "executeAdvanceCallbacks();", "callbackTicks"),
        (8, "executeTimers();", "timerTicks"),
        (4, "doMouseDrag();", "mouseDragTicks"),
        (4, "advanceLiveChars();", "liveCharsTicks"),
        (4, "_movieLoader.processCompletedRequests();", "loaderTicks"),
        (4, "processActionQueue();", "actionTicks"),
        (4, "cleanupAndCollect();", "cleanupTicks"),
    )
    for n, call, metric in phases:
        prefix = " " * n
        section = replace_once(section, prefix + call,
            prefix + "{\n" + prefix + "    VmPhase measure(" + metric + ");\n" +
            prefix + "    " + call + "\n" + prefix + "}")
    return text[:start] + section + text[end:]


def optimize_display_name_lookup(name, text):
    if name.name == "movie_root.h":
        text = replace_once(text, "    LiveChars _liveChars;", """    LiveChars _liveChars;
    // Sticky for this root. Removal and depth changes cannot create a new name.
    std::bitset<8192> _displayNames;
    struct DisplayLevelName {
        string_table::key name = 0;
        unsigned level = 0;
        bool modern = false;
        bool matches = false;
    };
    DisplayLevelName _displayLevelNames[128] = {};""")
        return replace_once(text, "    /// Reset stage to its initial state", """    void rememberDisplayName(const ObjectURI& uri);
    bool mayHaveDisplayName(const ObjectURI& uri, bool caseless) const;
    bool parseDisplayLevel(const ObjectURI& uri, int version, unsigned& level);

    /// Reset stage to its initial state""")
    if name.name == "DisplayObject.h":
        return replace_once(text, """    void set_name(const ObjectURI& uri) {
        _name = uri;
    }""", "    void set_name(const ObjectURI& uri);")
    if name.name == "DisplayObject.cpp":
        text = replace_once(text, "void\nDisplayObject::set_event_handlers(", """void
DisplayObject::set_name(const ObjectURI& uri)
{
    _name = uri;
    stage().rememberDisplayName(_name);
}

void
DisplayObject::set_event_handlers(""")
        return replace_once(text, """    const std::string& propname = uri.toString(st);

    // Check _level0.._level9
    unsigned int levelno;
    if (isLevelTarget(getSWFVersion(*o), propname, levelno)) {
        movie_root& mr = getRoot(*getObject(&obj));""", """    movie_root& mr = getRoot(*o);

    // Parse the level name separately from looking up the currently loaded movie.
    unsigned int levelno;
    if (mr.parseDisplayLevel(uri, getSWFVersion(*o), levelno)) {""")
    if name.name == "MovieClip.cpp":
        return replace_once(text, """    // Try items on our display list.
    DisplayObject* ch = _displayList.getDisplayObjectByName(st, uri,
            caseless(*obj));""", """    const bool ignoreCase = caseless(*obj);
    if (!stage().mayHaveDisplayName(uri, ignoreCase)) return nullptr;
    // Try items on our display list.
    DisplayObject* ch = _displayList.getDisplayObjectByName(st, uri, ignoreCase);""")

    text = """#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_display_name_mode = 1;
volatile std::uint32_t gnash_display_name_profile[2] = {};
volatile std::uint32_t gnash_extended_name_mode = 1;
volatile std::uint32_t gnash_extended_name_profile[4] = {};
volatile std::uint32_t gnash_key_stage_trace = 0;
volatile std::uint32_t gnash_key_stage_ticks[4] = {};
}
""" + text
    text = replace_once(text, "bool\nmovie_root::keyEvent(", """void
movie_root::rememberDisplayName(const ObjectURI& uri)
{
    const auto exact = getName(uri);
    const auto folded = uri.noCase(_vm.getStringTable());
    if (exact && exact < _displayNames.size()) _displayNames[exact] = true;
    if (folded && folded < _displayNames.size()) _displayNames[folded] = true;
}

bool
movie_root::mayHaveDisplayName(const ObjectURI& uri, bool caseless) const
{
    const auto mode = gnash_display_name_mode;
    if (!mode) return true;
    const auto name = caseless ? uri.noCase(_vm.getStringTable()) : getName(uri);
    // Unnamed objects and names outside the tracked range use the scan.
    if (!name || name >= _displayNames.size()) return true;
    const bool reserved = name < NSV::INTERNAL_HIGHEST_LOWERCASE;
    const auto check = reserved ? mode : gnash_extended_name_mode;
    if (!check) return true;
    auto* profile = reserved ? gnash_display_name_profile : gnash_extended_name_profile;
    if (check == 2) ++profile[0];
    if (_displayNames[name]) return true;
    if (check == 2) ++profile[1];
    return false;
}

bool
movie_root::parseDisplayLevel(const ObjectURI& uri, int version, unsigned& level)
{
    auto& table = _vm.getStringTable();
    const auto mode = gnash_extended_name_mode;
    if (!mode) return isLevelTarget(version, uri.toString(table), level);
    const auto name = getName(uri);
    if (!name) return false;
    const bool modern = version > 6;
    constexpr auto capacity = sizeof(_displayLevelNames) / sizeof(_displayLevelNames[0]);
    auto& cached = _displayLevelNames[(name * 2 + modern) % capacity];
    if (cached.name == name && cached.modern == modern) {
        if (mode == 2) ++gnash_extended_name_profile[2];
        if (cached.matches) level = cached.level;
        return cached.matches;
    }
    if (mode == 2) ++gnash_extended_name_profile[3];
    const auto& text = uri.toString(table);
    if (text.empty()) return false;
    const bool matches = isLevelTarget(version, text, level);
    cached = {name, matches ? level : 0, modern, matches};
    return matches;
}

bool
movie_root::keyEvent(""")
    start = text.index("movie_root::keyEvent(")
    end = text.index("movie_root::mouseWheel(", start)
    section = text[start:end]
    section = replace_once(section, "    _lastKeyEvent = k;", """    const bool keyTrace = down && gnash_key_stage_trace;
    auto traceStart = keyTrace ? h1::rasterTicks() : 0;
    const auto tracePhase = [&](unsigned phase) {
        if (!keyTrace) return;
        const auto end = h1::rasterTicks();
        gnash_key_stage_ticks[phase] = end - traceStart;
        traceStart = end;
    };
    _lastKeyEvent = k;""")
    section = replace_once(section, "    // Broadcast event to Key._listeners.",
        "    tracePhase(0);\n\n    // Broadcast event to Key._listeners.")
    section = replace_once(section, "    if (down) {\n\n        // NB: Button handling",
        "    tracePhase(1);\n    if (down) {\n\n        // NB: Button handling")
    section = replace_once(section, "    processActionQueue();", """    tracePhase(2);
    processActionQueue();
    tracePhase(3);""")
    return text[:start] + section + text[end:]


def inline_frame_events(name, text):
    if name.name == "movie_root.h":
        return replace_once(text, """    /// A number of queues of code to execute
    //
    /// This is a ptr_deque because it needs no insertion in the middle but
    /// frequent push_back and pop_front. We also have to traverse it, so
    /// a queue is not usable.
    typedef std::array<boost::ptr_deque<ExecutableCode>, PRIORITY_SIZE>
        ActionQueue;""", """    // A frame event stores its target directly in the same queue as script code.
    class QueuedAction {
    public:
        explicit QueuedAction(std::unique_ptr<ExecutableCode> code);
        explicit QueuedAction(MovieClip* enterFrameTarget);
        QueuedAction(QueuedAction&&) noexcept;
        QueuedAction& operator=(QueuedAction&&) noexcept;
        ~QueuedAction();
        void execute() const;
        void markReachableResources() const;
        DisplayObject* target() const;
        bool isInlineFrame() const { return _frameTarget != nullptr; }
    private:
        std::unique_ptr<ExecutableCode> _code;
        MovieClip* _frameTarget = nullptr;
    };

    typedef std::array<std::deque<QueuedAction>, PRIORITY_SIZE> ActionQueue;
    void pushEnterFrame(MovieClip* target);""").replace(
            "#include <boost/ptr_container/ptr_deque.hpp>", "#include <deque>\n#include <memory>")
    if name.name == "MovieClip.cpp":
        text = '#include <cstdint>\nextern "C" volatile std::uint32_t gnash_inline_enter_frame_mode;\n' + text
        return replace_once(text,
            "    queueEvent(event_id(event_id::ENTER_FRAME), movie_root::PRIORITY_DOACTION);",
            """    if (gnash_inline_enter_frame_mode) stage().pushEnterFrame(this);
    else queueEvent(event_id(event_id::ENTER_FRAME), movie_root::PRIORITY_DOACTION);""")

    text = """#include <algorithm>
#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_inline_enter_frame_mode = 1;
volatile std::uint32_t gnash_inline_enter_frame_profile[3] = {};
volatile std::uint32_t gnash_action_queue_trace = 0;
volatile std::uint32_t gnash_action_queue_cost[4] = {};
}
""" + text
    start = text.index("/// Identify and delete ExecutableCode that matches a particular target.")
    end = text.index("void\nclear(movie_root::ActionQueue&", start)
    text = text[:start] + text[end:]
    text = replace_once(text, """    while (!q.empty()) {

        const std::unique_ptr<ExecutableCode> code(q.pop_front().release());
        code->execute();
        h1::serviceAudioDuringWork();""", """    const bool trace = gnash_action_queue_trace != 0;
    while (!q.empty()) {
        auto action = std::move(q.front());
        q.pop_front();
        if (trace) {
            const unsigned metric = action.isInlineFrame() ? 0 : 2;
            const auto started = h1::rasterTicks();
            action.execute();
            ++gnash_action_queue_cost[metric];
            gnash_action_queue_cost[metric + 1] += h1::rasterTicks() - started;
        } else {
            action.execute();
        }
        h1::serviceAudioDuringWork();""")
    text = replace_once(text, "    pr.erase_if(RemoveTargetCode(target));", """    pr.erase(std::remove_if(pr.begin(), pr.end(), [target](const QueuedAction& action) {
        return action.target() == target;
    }), pr.end());""")
    text = replace_once(text, "    _actionQueue[lvl].push_back(code.release());",
        "    _actionQueue[lvl].emplace_back(std::move(code));")
    text = replace_once(text, "    _actionQueue[PRIORITY_DOACTION].push_back(code.release());",
        "    _actionQueue[PRIORITY_DOACTION].emplace_back(std::move(code));")
    text = replace_once(text, """        std::for_each(q.begin(), q.end(),
                std::mem_fun_ref(&ExecutableCode::markReachableResources));""",
        "        for (const auto& action : q) action.markReachableResources();")
    return replace_once(text, "void\nmovie_root::pushAction(std::unique_ptr<ExecutableCode> code, size_t lvl)", """movie_root::QueuedAction::QueuedAction(std::unique_ptr<ExecutableCode> code) : _code(std::move(code)) {}
movie_root::QueuedAction::QueuedAction(MovieClip* target) : _frameTarget(target) {}
movie_root::QueuedAction::QueuedAction(QueuedAction&&) noexcept = default;
movie_root::QueuedAction& movie_root::QueuedAction::operator=(QueuedAction&&) noexcept = default;
movie_root::QueuedAction::~QueuedAction() = default;

void movie_root::QueuedAction::execute() const
{
    if (_code) {
        _code->execute();
        return;
    }
    const auto mode = gnash_inline_enter_frame_mode;
    if (_frameTarget->isDestroyed()) {
        if (mode == 2) ++gnash_inline_enter_frame_profile[2];
        return;
    }
    if (mode == 2) ++gnash_inline_enter_frame_profile[1];
    _frameTarget->notifyEvent(event_id(event_id::ENTER_FRAME));
}

void movie_root::QueuedAction::markReachableResources() const
{
    if (_code) _code->markReachableResources();
    else if (_frameTarget) _frameTarget->setReachable();
}

DisplayObject* movie_root::QueuedAction::target() const
{
    return _code ? _code->target() : _frameTarget;
}

void movie_root::pushEnterFrame(MovieClip* target)
{
    _actionQueue[PRIORITY_DOACTION].emplace_back(target);
    if (gnash_inline_enter_frame_mode == 2) ++gnash_inline_enter_frame_profile[0];
}

void
movie_root::pushAction(std::unique_ptr<ExecutableCode> code, size_t lvl)""")


def specialize_enter_frame_dispatch(name, text):
    if name.name == "PropertyList.h":
        return replace_once(text, "    DSOTEXPORT Property* getProperty(const ObjectURI& uri) const;",
            """    DSOTEXPORT Property* getProperty(const ObjectURI& uri) const;
    Property* getEnterFrameProperties(bool caseless, bool profile, Property*& prototype) const;""")
    if name.name == "PropertyList.cpp":
        text = '#include "namedStrings.h"\n#include <cstdint>\nextern "C" volatile std::uint32_t gnash_enter_frame_lookup_profile[7];\n' + text
        text = replace_once(text, "std::uint32_t propertyGeneration = 0;", """std::uint32_t propertyGeneration = 0;

struct EnterFrameProperties {
    std::uint32_t generation;
    Property* handler;
    Property* prototype;
    bool caseless;
};

constexpr unsigned enterFrameLookups = 1024;
EnterFrameProperties enterFrameLookupCache[enterFrameLookups] = {};""")
        return replace_once(text, "std::pair<bool,bool>\nPropertyList::delProperty", """Property*
PropertyList::getEnterFrameProperties(bool caseless, bool profile, Property*& prototype) const
{
    const auto address = reinterpret_cast<std::uintptr_t>(this) >> 4;
    auto& cached = enterFrameLookupCache[(address ^ (address >> 10)) & (enterFrameLookups - 1)];
    if (_lookupGeneration && cached.generation == _lookupGeneration && cached.caseless == caseless) {
        if (profile) ++gnash_enter_frame_lookup_profile[3];
        prototype = cached.prototype;
        return cached.handler;
    }

    if (profile) ++gnash_enter_frame_lookup_profile[4];
    auto* handler = getProperty(NSV::PROP_ON_ENTER_FRAME);
    prototype = getProperty(NSV::PROP_uuPROTOuu);
    cached = {_lookupGeneration, handler, prototype, caseless};
    return handler;
}

std::pair<bool,bool>
PropertyList::delProperty""")
    if name.name == "as_object.h":
        text = replace_once(text, "    Property* findProperty(const ObjectURI& uri, as_object** owner = nullptr);",
            """    Property* findProperty(const ObjectURI& uri, as_object** owner = nullptr);
    Property* findEnterFrameHandler(bool profile);""")
        return replace_once(text, "void sendEvent(as_object& o, const as_environment& env, const ObjectURI& name);",
            """void sendEvent(as_object& o, const as_environment& env, const ObjectURI& name);
void sendEnterFrameEvent(as_object& o, const as_environment& env, bool profile);""")
    if name.name == "as_object.cpp":
        text = """#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_enter_frame_lookup_mode = 1;
volatile std::uint32_t gnash_enter_frame_lookup_profile[7] = {};
}
""" + text
        text = replace_once(text, "Property*\nas_object::findUpdatableProperty", """Property*
as_object::findEnterFrameHandler(bool profile)
{
    const int version = getSWFVersion(*this);
    int currentVersion = version;
    auto* current = this;
    for (unsigned depth = 0; depth < 8; ++depth) {
        Property* prototype = nullptr;
        auto* handler = current->_members.getEnterFrameProperties(currentVersion < 7, profile, prototype);
        if (handler && visible(*handler, version)) return handler;
        if (!prototype || !visible(*prototype, currentVersion)) return nullptr;

        const auto* value = prototype->plainValue();
        if (!value) break;
        auto* next = value->get_object();
        if (!next) {
            if (value->is_undefined() || value->is_null()) return nullptr;
            break;
        }
        if (next->displayObject()) return nullptr;
        current = next;
        currentVersion = getSWFVersion(*current);
    }

    // Re-enter the general walk for getters, boxed primitives and deep chains.
    // The fast walk has only inspected plain properties, so no getter ran yet.
    if (profile) ++gnash_enter_frame_lookup_profile[5];
    return findProperty(NSV::PROP_ON_ENTER_FRAME);
}

Property*
as_object::findUpdatableProperty""")
        return replace_once(text, "as_object*\ngetObjectWithPrototype(Global_as& gl, const ObjectURI& c)", """void
sendEnterFrameEvent(as_object& o, const as_environment& env, bool profile)
{
    if (profile) ++gnash_enter_frame_lookup_profile[1];
    if (auto* prop = o.findEnterFrameHandler(profile)) {
        if (profile) ++gnash_enter_frame_lookup_profile[2];
        fn_call::Args args;
        invoke(prop->getValue(o), env, &o, args);
    }
}

as_object*
getObjectWithPrototype(Global_as& gl, const ObjectURI& c)""")

    text = """#include <cstdint>
extern "C" {
extern volatile std::uint32_t gnash_enter_frame_lookup_mode;
extern volatile std::uint32_t gnash_enter_frame_lookup_profile[7];
}
""" + text
    return replace_once(text, "    if (isButtonEvent(id) && !isEnabled()) {", """    const auto enterFrameMode = id.id() == event_id::ENTER_FRAME ? gnash_enter_frame_lookup_mode : 0;
    if (enterFrameMode) {
        const bool profile = enterFrameMode == 2;
        std::unique_ptr<ExecutableCode> code;
        if (!get_event_handlers().empty()) {
            code = get_event_handler(id);
        } else if (profile) {
            ++gnash_enter_frame_lookup_profile[6];
        }
        if (code) {
            if (profile) ++gnash_enter_frame_lookup_profile[0];
            code->execute();
        }
        sendEnterFrameEvent(*getObject(this), get_environment(), profile);
        return;
    }

    if (isButtonEvent(id) && !isEnabled()) {""")


def cache_missing_enter_frame(name, text):
    if name.name == "PropertyList.h":
        text = replace_once(text,
            "    Property* getEnterFrameProperties(bool caseless, bool profile, Property*& prototype) const;",
            """    Property* getEnterFrameProperties(bool caseless, bool profile, Property*& prototype) const;
    std::uint32_t lookupGeneration() const { return _lookupGeneration; }
    void observeEnterFrameMiss(std::uint32_t epoch) { _enterFrameObservedEpoch = epoch; }""")
        return replace_once(text, "    std::uint32_t _lookupGeneration;", """    std::uint32_t _lookupGeneration;
    std::uint32_t _enterFrameObservedEpoch = 0;
    void invalidateLookup();""")

    if name.name == "PropertyList.cpp":
        text = """#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_enter_frame_miss_mode = 1;
volatile std::uint32_t gnash_enter_frame_miss_profile[5] = {};
std::uint32_t gnash_enter_frame_miss_epoch = 1;
}
""" + text
        mutation = "_lookupGeneration = newPropertyGeneration();"
        if text.count(mutation) != 9:
            raise ValueError("Unexpected number of PropertyList structural mutations")
        text = text.replace(mutation, "invalidateLookup();")
        return replace_once(text, "bool\nPropertyList::setValue(", """void invalidateEnterFrameMisses(bool prototypeWrite)
{
    // Zero permanently disables miss caching after revision counter exhaustion.
    if (!gnash_enter_frame_miss_epoch) return;
    ++gnash_enter_frame_miss_epoch;
    if (gnash_enter_frame_miss_mode == 2) ++gnash_enter_frame_miss_profile[prototypeWrite ? 4 : 3];
}

void PropertyList::invalidateLookup()
{
    if (_enterFrameObservedEpoch == gnash_enter_frame_miss_epoch) invalidateEnterFrameMisses(false);
    _lookupGeneration = newPropertyGeneration();
}

bool
PropertyList::setValue(""")

    if name.name == "Property.h":
        text = replace_once(text, "    const as_value* plainValue() const { return boost::get<as_value>(&_bound); }",
            """    const as_value* plainValue() const { return boost::get<as_value>(&_bound); }
    void observeEnterFramePrototype() const { _enterFramePrototypeObserved = true; }""")
        return replace_once(text, "\tmutable bool _destructive;", """\tmutable bool _destructive;
    mutable bool _enterFramePrototypeObserved = false;
    void enterFramePrototypeWrite(const as_value& value) const;""")

    if name.name == "Property.cpp":
        text = replace_once(text, "bool\nProperty::setValue(as_object& this_ptr, const as_value& value) const\n{",
            """void invalidateEnterFrameMisses(bool prototypeWrite);

void Property::enterFramePrototypeWrite(const as_value& value) const
{
    if (const auto* previous = plainValue()) {
        if (auto* object = previous->get_object()) {
            if (object == value.get_object()) return;
        } else if ((previous->is_undefined() || previous->is_null()) &&
                   (value.is_undefined() || value.is_null())) {
            return;
        }
    }
    invalidateEnterFrameMisses(true);
}

bool
Property::setValue(as_object& this_ptr, const as_value& value) const
{
    if (_enterFramePrototypeObserved) enterFramePrototypeWrite(value);""")
        return replace_once(text, "void\nProperty::setCache(const as_value& value)\n{", """void
Property::setCache(const as_value& value)
{
    if (_enterFramePrototypeObserved) enterFramePrototypeWrite(value);""")

    text = """#include <cstdint>
extern "C" {
extern volatile std::uint32_t gnash_enter_frame_miss_mode;
extern volatile std::uint32_t gnash_enter_frame_miss_profile[5];
extern std::uint32_t gnash_enter_frame_miss_epoch;
}
""" + text
    return replace_once(text, """Property*
as_object::findEnterFrameHandler(bool profile)
{
    const int version = getSWFVersion(*this);
    int currentVersion = version;
    auto* current = this;
    for (unsigned depth = 0; depth < 8; ++depth) {
        Property* prototype = nullptr;
        auto* handler = current->_members.getEnterFrameProperties(currentVersion < 7, profile, prototype);
        if (handler && visible(*handler, version)) return handler;
        if (!prototype || !visible(*prototype, currentVersion)) return nullptr;

        const auto* value = prototype->plainValue();
        if (!value) break;
        auto* next = value->get_object();
        if (!next) {
            if (value->is_undefined() || value->is_null()) return nullptr;
            break;
        }
        if (next->displayObject()) return nullptr;
        current = next;
        currentVersion = getSWFVersion(*current);
    }""", """namespace {
struct EnterFrameMiss {
    std::uint32_t epoch;
    std::uint32_t generation;
    int version;
};

constexpr unsigned enterFrameMissCount = 1024;
EnterFrameMiss enterFrameMisses[enterFrameMissCount] = {};
}

Property*
as_object::findEnterFrameHandler(bool profile)
{
    const int version = getSWFVersion(*this);
    const auto mode = gnash_enter_frame_miss_mode;
    const auto epoch = mode ? gnash_enter_frame_miss_epoch : 0;
    const auto generation = _members.lookupGeneration();
    const auto address = reinterpret_cast<std::uintptr_t>(this) >> 4;
    auto& cached = enterFrameMisses[(address ^ (address >> 10)) & (enterFrameMissCount - 1)];
    bool memoize = epoch && generation;
    if (memoize && cached.epoch == epoch && cached.generation == generation && cached.version == version) {
        if (mode == 2) ++gnash_enter_frame_miss_profile[0];
        return nullptr;
    }
    if (mode == 2) ++gnash_enter_frame_miss_profile[1];

    const auto finishMiss = [&]() -> Property* {
        if (memoize) {
            cached = {epoch, generation, version};
            if (mode == 2) ++gnash_enter_frame_miss_profile[2];
        }
        return nullptr;
    };

    int currentVersion = version;
    auto* current = this;
    for (unsigned depth = 0; depth < 8; ++depth) {
        Property* prototype = nullptr;
        auto* handler = current->_members.getEnterFrameProperties(currentVersion < 7, profile, prototype);
        if (handler && visible(*handler, version)) return handler;
        // A hidden handler could become visible without changing the list structure.
        if (handler) memoize = false;
        if (memoize) current->_members.observeEnterFrameMiss(epoch);
        if (!prototype) return finishMiss();
        // A hidden prototype could gain a suffix independently of the property list.
        if (!visible(*prototype, currentVersion)) return nullptr;

        const auto* value = prototype->plainValue();
        if (!value) break;
        auto* next = value->get_object();
        // A display-object boundary can change independently of property lists.
        if (next) {
            if (next->displayObject()) return nullptr;
            if (&next->vm() != &vm()) memoize = false;
        } else if (!value->is_undefined() && !value->is_null()) {
            break;
        }
        if (memoize) prototype->observeEnterFramePrototype();
        if (!next) return finishMiss();
        current = next;
        currentVersion = getSWFVersion(*current);
    }""")


def profile_collection(text):
    text = """#include "raster_profile.h"
extern "C" {
extern std::uint32_t gnash_gc_gap;
volatile std::uint32_t gnash_gc_profile[6] = {};
}
""" + text
    text = replace_once(text, """        _maxNewCollectablesCount = gap;
    }""", """        _maxNewCollectablesCount = gap;
    }
    // The diagnostic can compare a larger collection interval on the same build.
    if (gnash_gc_gap) _maxNewCollectablesCount = gnash_gc_gap;
    gnash_gc_profile[5] = _maxNewCollectablesCount;""")
    return replace_once(text, """    // Mark all resources as reachable
    markReachable();

    // clean unreachable resources, and mark the others as reachable again
    cleanUnreachable();""", """    ++gnash_gc_profile[0];
    if (_resListSize > gnash_gc_profile[4]) gnash_gc_profile[4] = _resListSize;
    const auto started = h1::rasterTicks();
    // Mark all resources as reachable
    markReachable();
    const auto marked = h1::rasterTicks();

    // clean unreachable resources, and mark the others as reachable again
    const auto deleted = cleanUnreachable();
    const auto swept = h1::rasterTicks();
    gnash_gc_profile[1] += marked - started;
    gnash_gc_profile[2] += swept - marked;
    gnash_gc_profile[3] += deleted;""")


def update_raster(text):
    text = replace_once(text, "buildPaths(AggPaths& dest, const GnashPaths& paths)",
                        "buildFilledCurves(AggPaths& dest, const GnashPaths& paths)")
    text = replace_once(text, """    std::for_each(paths.begin(), paths.end(), GnashToAggPath(dest, 0.05));""",
        """    GnashToAggPath convert(0.05);
    for (size_t i = 0; i < paths.size(); ++i) {
        const Path& path = paths[i];
        if ((path.m_fill0 || path.m_fill1) &&
            std::any_of(path.m_edges.begin(), path.m_edges.end(),
                        [](const Edge& edge) { return !edge.straight(); })) {
            convert.write(dest[i], path);
        }
    }""")
    text = replace_once(text, """    void operator()(const Path& in)
    {
        agg::path_storage& p = *_it;
""", """    void write(agg::path_storage& p, const Path& in) const
    {
""")
    text = replace_once(text, """        ++_it;
    }

private:
    AggPaths& _dest;
    AggPaths::iterator _it;
    const double _shift;""", """    }

private:
    const double _shift;""")
    text = replace_once(text, """    GnashToAggPath(AggPaths& dest, double shift = 0)
        :
        _dest(dest),
        _it(_dest.begin()),
        _shift(shift)""", """    explicit GnashToAggPath(double shift) : _shift(shift)""")
    if text.count("buildPaths(agg_paths, paths);") != 2:
        raise ValueError("Unexpected AGG fill path callers")
    text = text.replace("buildPaths(agg_paths, paths);", "buildFilledCurves(agg_paths, paths);")
    text = replace_once(text, """      agg::path_storage& new_path = dest[pno];
      
      bool hinting=false""", """      if (!this_path.m_line) continue;
      agg::path_storage& new_path = dest[pno];
      
      bool hinting=false""")
    text = replace_once(text, """        GnashPaths paths;
        apply_matrix_to_path(objpaths, paths, mat);""", """        if (!m_drawing_mask && _clipbounds_selected.empty()) return;
        GnashPaths paths;
        apply_matrix_to_path(objpaths, paths, mat);""")
    text = replace_once(text, """        // add path to the compound rasterizer
        rasc.add_path(curve);""", """        // Straight edges already use integer screen twips. Feed AGG's
        // integer entry point with the same quantized positions.
        if (this_path_agg.total_vertices()) {
            rasc.add_path(curve);
        } else {
            rasc.move_to(fillSubpixel(this_path_gnash.ap.x), fillSubpixel(this_path_gnash.ap.y));
            for (const Edge& edge : this_path_gnash.m_edges) {
                rasc.line_to(fillSubpixel(edge.ap.x), fillSubpixel(edge.ap.y));
            }
        }""")
    return replace_once(text, """// --- ALPHA MASK BUFFER CONTAINER""",
        """// AGG uses 256 units per pixel. Filled paths are shifted one twip
// (0.05 pixels) and rounded to the nearest AGG subpixel.
inline int fillSubpixel(int twips)
{
    if (twips < -33554431 || twips > 33554430) {
        return agg::ras_conv_int::upscale(twipsToPixels(twips) + 0.05);
    }
    const int units = (twips + 1) * 64;
    return (units + (units < 0 ? -2 : 2)) / 5;
}

// --- ALPHA MASK BUFFER CONTAINER""")


def decompose_axis_matrix(text):
    text = '''#include <cstdint>
#include <cstring>
extern "C" {
volatile std::uint32_t gnash_axis_decompose_mode = 1;
// Horizontal scale, vertical scale, zero rotation, and verification mismatches.
volatile std::uint32_t gnash_axis_decompose_profile[4] = {};
}
''' + text
    for primary, shear, direction, metric in (("a", "b", "x", 0), ("d", "c", "y", 1)):
        before = f"""SWFMatrix::get_{direction}_scale() const
{{
    const double {primary}2 = std::pow(static_cast<double>({primary}()), 2);
    const double {shear}2 = std::pow(static_cast<double>({shear}()), 2);
    return std::sqrt({primary}2 + {shear}2) / 65536.0;
}}"""
        after = f"""SWFMatrix::get_{direction}_scale() const
{{
    const auto original = [&] {{
        const double {primary}2 = std::pow(static_cast<double>({primary}()), 2);
        const double {shear}2 = std::pow(static_cast<double>({shear}()), 2);
        return std::sqrt({primary}2 + {shear}2) / 65536.0;
    }};
    const auto mode = gnash_axis_decompose_mode;
    const auto component = {primary}();
    // Within this range, the square is exact in a double and its square
    // root is the unsigned magnitude of the original fixed-point value.
    constexpr int exactSquareLimit = 1 << 26;
    if (!mode || {shear}() || component < -exactSquareLimit || component > exactSquareLimit)
        return original();
    const double scale = static_cast<double>(std::abs(component)) / 65536.0;
    if (mode >= 2) ++gnash_axis_decompose_profile[{metric}];
    if (mode == 3) {{
        const double expected = original();
        if (std::memcmp(&scale, &expected, sizeof(scale)) != 0) {{
            ++gnash_axis_decompose_profile[3];
            return expected;
        }}
    }}
    return scale;
}}"""
        text = replace_once(text, before, after)
    return replace_once(text, """SWFMatrix::get_rotation() const
{
    return rotationX(*this);
}""", """SWFMatrix::get_rotation() const
{
    const auto mode = gnash_axis_decompose_mode;
    if (!mode || b() || a() <= 0) return rotationX(*this);
    const double rotation = 0.0;
    if (mode >= 2) ++gnash_axis_decompose_profile[2];
    if (mode == 3) {
        const double expected = rotationX(*this);
        if (std::memcmp(&rotation, &expected, sizeof(rotation)) != 0) {
            ++gnash_axis_decompose_profile[3];
            return expected;
        }
    }
    return rotation;
}""")


def cache_large_display_names(name, text):
    if name.name == "DisplayObject.cpp":
        return replace_once(text, """DisplayObject::set_name(const ObjectURI& uri)
{
    _name = uri;""", """DisplayObject::set_name(const ObjectURI& uri)
{
    if (getName(_name) != getName(uri)) {
        if (const auto* movie = dynamic_cast<const MovieClip*>(parent())) {
            movie->getDisplayList().invalidateNameLookup();
        }
    }
    _name = uri;""")

    if name.name == "DisplayList.h":
        text = replace_once(text, '#include "snappingrange.h"',
            '#include "snappingrange.h"\n#include "display_name_revision.h"')
        text = replace_once(text, """            const ObjectURI& uri, bool caseless) const;""",
            """            const ObjectURI& uri, bool caseless) const;

    void invalidateNameLookup() const { _nameLookup.invalidate(); }""")
        return replace_once(text, "\tcontainer_type _charsByDepth;",
            "\tcontainer_type _charsByDepth;\n    h1::DisplayNameRevision _nameLookup;")

    text = """#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_child_name_cache_mode = 1;
volatile std::uint32_t gnash_child_name_cache_profile[5] = {};
}
""" + text
    text = replace_once(text, "class NameEquals\n", """struct NamedChildResult {
    std::uint32_t revision = 0;
    string_table::key name = 0;
    const string_table* table = nullptr;
    DisplayObject* child = nullptr;
    bool caseless = false;
};

// Each list has a unique revision during its lifetime, including when its
// address is subsequently reused by a different list.
constexpr unsigned nameCacheSize = 256;
NamedChildResult namedChildResults[nameCacheSize];
std::uint32_t lastNameRevision = 0;

class NameEquals
""")
    lookup = text.index("\nDisplayList::getDisplayObjectByName(")
    start = text.index("    const container_type::const_iterator e = _charsByDepth.end();", lookup)
    end = text.index("\n}", start)
    text = text[:start] + """    const auto find = [&]() -> DisplayObject* {
        const auto end = _charsByDepth.end();
        const auto found = std::find_if(_charsByDepth.begin(), end, NameEquals(st, uri, caseless));
        return found == end ? nullptr : *found;
    };
    const auto mode = gnash_child_name_cache_mode;
    const auto name = getName(uri);
    if (!mode || !name || _charsByDepth.size() < 48) return find();
    const auto revision = _nameLookup.get(lastNameRevision);
    if (!revision) return find();

    const bool profile = mode >= 2;
    const unsigned hash = static_cast<unsigned>(name) ^ (revision * 0x9e3779b9u) ^
        (static_cast<unsigned>(caseless) << 7);
    auto& entry = namedChildResults[hash % nameCacheSize];
    if (entry.revision == revision && entry.name == name && entry.table == &st &&
            entry.caseless == caseless && (!entry.child || !entry.child->isDestroyed())) {
        if (profile) ++gnash_child_name_cache_profile[entry.child ? 0 : 1];
        if (mode == 3) {
            auto* expected = find();
            ++gnash_child_name_cache_profile[3];
            if (expected != entry.child) {
                ++gnash_child_name_cache_profile[4];
                entry.child = expected;
            }
        }
        return entry.child;
    }

    auto* child = find();
    entry = {revision, name, &st, child, caseless};
    if (profile) ++gnash_child_name_cache_profile[2];
    return child;""" + text[end:]
    for method in ("placeDisplayObject", "add", "replaceDisplayObject", "removeDisplayObject",
                   "swapDepths", "insertDisplayObject", "unload", "destroy", "mergeDisplayList",
                   "reinsertRemovedCharacter"):
        start = text.index(f"\nDisplayList::{method}(")
        body = text.index("\n{\n", start) + len("\n{\n")
        guard = "    h1::DisplayNameMutation changingNames(_nameLookup);\n"
        if method == "mergeDisplayList":
            guard += "    h1::DisplayNameMutation movingNames(newList._nameLookup);\n"
        text = text[:body] + guard + text[body:]
    return replace_once(text, "    _charsByDepth.remove_if(std::mem_fn(&DisplayObject::unloaded));",
        """    _charsByDepth.remove_if([&](const DisplayObject* child) {
        if (!child->unloaded()) return false;
        _nameLookup.invalidate();
        return true;
    });""")


def trim_opaque_prefix(name, text):
    if name.name == "Renderer.h":
        return replace_once(text, "            geometry::Range2d<int>&) const { return false; }",
            """            geometry::Range2d<int>&) const { return false; }

    virtual bool beginOpaquePrefix(const geometry::Range2d<int>&) { return false; }
    virtual void endOpaquePrefix() {}""")
    if name.name == "DisplayList.cpp":
        begin = text.index("\nDisplayList::display(Renderer& renderer, const Transform& base, bool allowOpaqueCover)")
        end = text.index("\nvoid\nDisplayList::omit_display()", begin)
        section = text[begin:end]
        section = replace_once(section, "    std::vector<int> clipDepthStack;", """    struct RestorePrefix {
        Renderer* active;
        void restore() {
            if (!active) return;
            active->endOpaquePrefix();
            active = nullptr;
        }
        ~RestorePrefix() { restore(); }
    } trim{coveringObject && renderer.beginOpaquePrefix(cover) ? &renderer : nullptr};

    std::vector<int> clipDepthStack;""")
        section = replace_once(section, "        DisplayObject* ch = *it;", """        DisplayObject* ch = *it;
        if (ch == coveringObject) trim.restore();""")
        return text[:begin] + section + text[end:]

    text = """#include "opaque_clip_prefix.h"
#include <cstdint>
extern "C" {
extern volatile std::uint32_t gnash_opaque_trim_mode;
extern volatile std::uint32_t gnash_opaque_trim_profile[4];
}
""" + text
    text = replace_once(text, "    ClipBounds _clipbounds;", """    ClipBounds _clipbounds;
    ClipBounds _opaquePrefixClips;
    bool _opaquePrefixActive = false;""")
    return replace_once(text, "    bool opaqueCover(const SWF::ShapeRecord& shape, const Transform& xform,",
        """    bool beginOpaquePrefix(const geometry::Range2d<int>& cover) override
    {
        const auto mode = gnash_opaque_trim_mode;
        if (!mode || !std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value ||
                _opaquePrefixActive || m_drawing_mask || !_alphaMasks.empty() ||
                _clipbounds.size() != 1) return false;
        const auto removed = h1::opaquePrefixStrips(_clipbounds.front(), cover, _opaquePrefixClips);
        if (!removed) return false;
        _clipbounds_selected.clear();
        _opaquePrefixClips.swap(_clipbounds);
        _opaquePrefixActive = true;
        if (mode == 2) {
            ++gnash_opaque_trim_profile[0];
            gnash_opaque_trim_profile[1] += removed;
            gnash_opaque_trim_profile[2] += _clipbounds.size();
        }
        return true;
    }

    void endOpaquePrefix() override
    {
        if (!_opaquePrefixActive) return;
        _clipbounds_selected.clear();
        _clipbounds.swap(_opaquePrefixClips);
        _opaquePrefixClips.clear();
        _opaquePrefixActive = false;
        if (gnash_opaque_trim_mode == 2) ++gnash_opaque_trim_profile[3];
    }

    bool opaqueCover(const SWF::ShapeRecord& shape, const Transform& xform,""")


def omit_opaque_covered_objects(name, text):
    if name.name == "Renderer.h":
        return replace_once(text, """    virtual void drawShape(const SWF::ShapeRecord& shape,
            const Transform& xform) = 0;""", """    virtual void drawShape(const SWF::ShapeRecord& shape,
            const Transform& xform) = 0;

    virtual bool opaqueCover(const SWF::ShapeRecord&, const Transform&,
            geometry::Range2d<int>&) const { return false; }""")
    if name.name == "DefineShapeTag.h":
        return replace_once(text, "    const SWFRect& bounds() const { return _shape.getBounds(); }",
            """    const SWFRect& bounds() const { return _shape.getBounds(); }
    const ShapeRecord& shapeForOpaqueCover() const {
        materialize();
        return _shape;
    }""")
    if name.name == "Shape.h":
        return replace_once(text, "    bool hasSameDefinition(const Shape& other) const {",
            """    bool opaqueCover(Renderer& renderer, const Transform& base, geometry::Range2d<int>& pixels) const;

    bool hasSameDefinition(const Shape& other) const {""")
    if name.name == "Shape.cpp":
        text = replace_once(text, '#include "Shape.h"', '#include "Shape.h"\n#include "Renderer.h"')
        return replace_once(text, "void  \nShape::display(", """bool
Shape::opaqueCover(Renderer& renderer, const Transform& base, geometry::Range2d<int>& pixels) const
{
    const Transform xform = base * transform();
    SWFRect bounds;
    bounds.expand_to_transformed_rect(xform.matrix, _def->bounds());
    const auto extent = renderer.world_to_pixel(bounds);
    if (!extent.isFinite() || std::int64_t(extent.getMaxX()) - extent.getMinX() < 124 ||
            std::int64_t(extent.getMaxY()) - extent.getMinY() < 76 ||
            !renderer.bounds_in_clipping_area(bounds.getRange())) return false;
    return renderer.opaqueCover(_def->shapeForOpaqueCover(), xform, pixels);
}

void  
Shape::display(""")
    if name.name == "DisplayObject.h":
        return replace_once(text, "    bool boundsInClippingArea(Renderer& renderer) const;",
            """    bool boundsInClippingArea(Renderer& renderer,
        const geometry::Range2d<int>* coveredPixels = nullptr) const;""")
    if name.name == "DisplayObject.cpp":
        text = '#include <cstdint>\nextern "C" {\n' + \
            'extern volatile std::uint32_t gnash_opaque_cover_mode;\n' + \
            'extern volatile std::uint32_t gnash_opaque_cover_profile[2];\n}\n' + text
        text = replace_once(text, "DisplayObject::boundsInClippingArea(Renderer& renderer) const",
            """DisplayObject::boundsInClippingArea(Renderer& renderer,
    const geometry::Range2d<int>* coveredPixels) const""")
        return replace_once(text, "    return renderer.bounds_in_clipping_area(mybounds.getRange());",
            """    if (coveredPixels) {
        const auto pixels = renderer.world_to_pixel(mybounds);
        if (pixels.isFinite() && pixels.getMinX() >= coveredPixels->getMinX() + 2 &&
                pixels.getMinY() >= coveredPixels->getMinY() + 2 &&
                pixels.getMaxX() <= coveredPixels->getMaxX() - 2 &&
                pixels.getMaxY() <= coveredPixels->getMaxY() - 2) {
            if (gnash_opaque_cover_mode == 2) ++gnash_opaque_cover_profile[1];
            return false;
        }
    }
    return renderer.bounds_in_clipping_area(mybounds.getRange());""")
    if name.name == "MovieClip.cpp":
        return replace_once(text, "    _displayList.display(renderer, xform);", """    const bool oldRoot = !parent() && getDefinitionVersion() > 0 && getDefinitionVersion() <= 7 &&
        getBlendMode() <= DisplayObject::BLENDMODE_NORMAL && !gnash_had_dynamic_mask &&
        !isMaskLayer() && !isDynamicMask() && !getMask();
    _displayList.display(renderer, xform, oldRoot);""")
    if name.name == "DisplayList.h":
        return replace_once(text, "\tvoid display(Renderer& renderer, const Transform& xform);", """    void display(Renderer& renderer, const Transform& xform, bool allowOpaqueCover = false);
    const DisplayObject* firstUnmaskedDrawable() const;""")
    if name.name == "DisplayList.cpp":
        text = '#include <cstdint>\nextern "C" {\n' + \
            'extern volatile std::uint32_t gnash_opaque_cover_mode;\n' + \
            'extern volatile std::uint32_t gnash_opaque_cover_profile[2];\n}\n' + text
        text = replace_once(text, """void
DisplayList::display(Renderer& renderer, const Transform& base)
{
    testInvariant();""", """const DisplayObject*
DisplayList::firstUnmaskedDrawable() const
{
    for (const auto* object : _charsByDepth) {
        if (object->unloaded() || object->isDestroyed()) continue;
        if (hasMaskRelationship(object)) return nullptr;
        if (object->visible()) return object;
    }
    return nullptr;
}

void
DisplayList::display(Renderer& renderer, const Transform& base, bool allowOpaqueCover)
{
    testInvariant();

    geometry::Range2d<int> cover;
    const DisplayObject* coveringObject = nullptr;
    const auto mode = allowOpaqueCover ? gnash_opaque_cover_mode : 0u;
    if (mode) {
        unsigned candidates = 0;
        for (auto it = _charsByDepth.rbegin(); it != _charsByDepth.rend() && candidates < 12; ++it) {
            const auto* object = *it;
            if (object->unloaded() || object->isDestroyed() || !object->visible() ||
                    hasMaskRelationship(object) || object->getBlendMode() > DisplayObject::BLENDMODE_NORMAL) continue;
            ++candidates;
            const auto* shape = dynamic_cast<const Shape*>(object);
            Transform placement = base;
            if (const auto* movie = dynamic_cast<const MovieClip*>(object)) {
                const auto* leaf = movie->getDisplayList().firstUnmaskedDrawable();
                if (!leaf || leaf->getBlendMode() > DisplayObject::BLENDMODE_NORMAL) continue;
                shape = dynamic_cast<const Shape*>(leaf);
                placement = base * movie->transform();
            }
            if (shape && shape->opaqueCover(renderer, placement, cover)) {
                if (std::none_of(_charsByDepth.begin(), _charsByDepth.end(), hasMaskRelationship)) {
                    coveringObject = object;
                    if (mode == 2) ++gnash_opaque_cover_profile[0];
                }
                break;
            }
        }
    }""")
        return replace_once(text, "        if (ch->boundsInClippingArea(renderer)) {", """        const geometry::Range2d<int>* coveredPixels = nullptr;
        if (coveringObject && depth < coveringObject->get_depth()) {
            const auto* movie = dynamic_cast<const MovieClip*>(ch);
            if ((movie && movie->getDefinitionVersion() <= 7 && movie->getDisplayList().hasOnlySimpleRewindLeaves()) ||
                    dynamic_cast<const Shape*>(ch) || dynamic_cast<const StaticText*>(ch)) coveredPixels = &cover;
        }
        if (ch->boundsInClippingArea(renderer, coveredPixels)) {""")

    return replace_once(text, "    void drawShape(const SWF::ShapeRecord& shape, const Transform& xform)", """    bool opaqueCover(const SWF::ShapeRecord& shape, const Transform& xform,
            geometry::Range2d<int>& pixels) const override
    {
        if (!std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value || m_drawing_mask ||
                !_alphaMasks.empty() || shape.subshapes().empty()) return false;
        const auto& first = shape.subshapes().front();
        const auto& paths = first.paths();
        const auto& fills = first.fillStyles();
        if (paths.size() != 1 || fills.size() != 1) return false;
        const auto& path = paths.front();
        h1::MaskRectangle rectangle;
        if (path.m_fill0 > 1 || path.m_fill1 > 1 || !h1::getMaskRectangle(path, rectangle)) return false;

        rgba color(0, 0, 0, 255);
        if (const auto* solid = boost::get<SolidFill>(&fills.front().fill)) color = solid->color();
        else {
            const auto* fill = boost::get<BitmapFill>(&fills.front().fill);
            if (!fill || fill->type() != BitmapFill::TILED) return false;
            const auto* bitmap = dynamic_cast<const agg_bitmap_info*>(fill->bitmap());
            if (!bitmap || bitmap->disposed() || bitmap->get_bpp() != 24) return false;
        }
        if (xform.colorTransform.transform(color).m_a != 255) return false;

        SWFMatrix projection = _pathStageMatrix;
        projection.concatenate(xform.matrix);
        if (projection.b() || projection.c() || projection.a() <= 0 || projection.d() <= 0) return false;
        point topLeft(rectangle.left, rectangle.top), bottomRight(rectangle.right, rectangle.bottom);
        projection.transform(topLeft);
        projection.transform(bottomRight);
        // Only pixels safely inside the fill can obscure earlier objects.
        const int left = std::max(0, topLeft.x / 20 + 2), top = std::max(0, topLeft.y / 20 + 2);
        const int right = std::min(static_cast<int>(xres) - 1, bottomRight.x / 20 - 2);
        const int bottom = std::min(static_cast<int>(yres) - 1, bottomRight.y / 20 - 2);
        if (right - left < 120 || bottom - top < 72) return false;
        pixels = geometry::Range2d<int>(left, top, right, bottom);
        return true;
    }

    void drawShape(const SWF::ShapeRecord& shape, const Transform& xform)""")


def localize_nested_rewind_damage(name, text):
    if name.name == "StaticText.h":
        return replace_once(text, "    const rgba& selectionColor() const {", """    bool hasSameUnselectedDefinition(const StaticText& other) const {
        return _def == other._def && _selectedText.none() && other._selectedText.none();
    }

    const rgba& selectionColor() const {""")
    if name.name == "DisplayList.h":
        return replace_once(text, "                          InvalidatedRanges* removedDamage);",
            """                          InvalidatedRanges* removedDamage, bool nestedDamage = false);
    bool hasOnlySimpleRewindLeaves() const;""")
    if name.name == "MovieClip.cpp":
        text = '#include <cstdint>\nextern "C" {\n' + \
            'extern volatile std::uint32_t gnash_nested_damage_mode;\n' + \
            'extern volatile std::uint32_t gnash_nested_damage_profile[5];\n}\n' + text
        return replace_once(text, """    _displayList.mergeDisplayList(tmplist, *this,
        usesLocalRewindDamage() ? &_rewindRemovedDamage : nullptr);""", """    const bool rootDamage = usesLocalRewindDamage();
    const auto nestedMode = parent() ? gnash_nested_damage_mode : 0u;
    bool nestedDamage = false;
    if (nestedMode) {
        if (nestedMode == 2) ++gnash_nested_damage_profile[0];
        bool simple = !invalidated() && !gnash_had_dynamic_mask && _drawable.getBounds().is_null();
        for (const DisplayObject* obj = this; simple && obj; obj = obj->parent()) {
            simple = obj->visible() && !obj->isMaskLayer() && !obj->isDynamicMask() && !obj->getMask() &&
                obj->getBlendMode() <= DisplayObject::BLENDMODE_NORMAL;
        }
        nestedDamage = simple && _displayList.hasOnlySimpleRewindLeaves() && tmplist.hasOnlySimpleRewindLeaves();
        if (nestedDamage && nestedMode == 2) ++gnash_nested_damage_profile[1];
    }
    _displayList.mergeDisplayList(tmplist, *this,
        rootDamage || nestedDamage ? &_rewindRemovedDamage : nullptr, nestedDamage);""")

    text = replace_once(text, '#include "Shape.h"', '''#include "Shape.h"
#include "StaticText.h"
#include "TextField.h"
extern "C" {
extern volatile std::uint32_t gnash_nested_damage_mode;
extern volatile std::uint32_t gnash_nested_damage_profile[5];
}
''')
    text = replace_once(text, """bool sameTimelineShapePixels(const DisplayObject& oldObject, const DisplayObject& newObject)
{
    const auto* oldShape = dynamic_cast<const Shape*>(&oldObject);
    const auto* newShape = dynamic_cast<const Shape*>(&newObject);
    return oldShape && newShape && !oldObject.invalidated() &&
        oldShape->hasSameDefinition(*newShape) &&""", """bool sameTimelinePlacement(const DisplayObject& oldObject, const DisplayObject& newObject)
{
    return !oldObject.invalidated() &&""")
    text = replace_once(text, """        getMatrix(oldObject) == getMatrix(newObject) && getCxForm(oldObject) == getCxForm(newObject);
}

}

void
DisplayList::replaceDisplayObject""", """        getMatrix(oldObject) == getMatrix(newObject) && getCxForm(oldObject) == getCxForm(newObject);
}

bool sameTimelineShapePixels(const DisplayObject& oldObject, const DisplayObject& newObject)
{
    const auto* oldShape = dynamic_cast<const Shape*>(&oldObject);
    const auto* newShape = dynamic_cast<const Shape*>(&newObject);
    return oldShape && newShape && oldShape->hasSameDefinition(*newShape) &&
        sameTimelinePlacement(oldObject, newObject);
}

bool sameTimelineTextPixels(const DisplayObject& oldObject, const DisplayObject& newObject)
{
    const auto* oldText = dynamic_cast<const StaticText*>(&oldObject);
    const auto* newText = dynamic_cast<const StaticText*>(&newObject);
    return oldText && newText && oldText->hasSameUnselectedDefinition(*newText) &&
        sameTimelinePlacement(oldObject, newObject);
}

}

void
DisplayList::replaceDisplayObject""")
    text = replace_once(text, """void
DisplayList::mergeDisplayList(DisplayList& newList, DisplayObject& o,
                              InvalidatedRanges* removedDamage)""", """bool
DisplayList::hasOnlySimpleRewindLeaves() const
{
    if (_charsByDepth.size() > 64) return false;
    for (const auto* object : _charsByDepth) {
        if (!object || object->unloaded() || object->isDestroyed() || hasMaskRelationship(object) ||
                object->getBlendMode() > DisplayObject::BLENDMODE_NORMAL ||
                !(dynamic_cast<const Shape*>(object) || dynamic_cast<const StaticText*>(object) ||
                  dynamic_cast<const TextField*>(object))) return false;
    }
    return true;
}

void
DisplayList::mergeDisplayList(DisplayList& newList, DisplayObject& o,
                              InvalidatedRanges* removedDamage, bool nestedDamage)""")
    return replace_once(text, """        if (oldObject && newObject && oldObject->get_ratio() == newObject->get_ratio() &&
                sameTimelineShapePixels(*oldObject, *newObject)) {
            newObject->clear_invalidated();
            ++gnash_rewind_damage_profile[0];
            return;
        }
        if (oldObject) oldObject->add_invalidated_bounds(*removedDamage, true);""", """        const bool profileNested = nestedDamage && gnash_nested_damage_mode == 2;
        if (oldObject && newObject && oldObject->get_ratio() == newObject->get_ratio()) {
            if (sameTimelineShapePixels(*oldObject, *newObject)) {
                newObject->clear_invalidated();
                ++gnash_rewind_damage_profile[0];
                if (profileNested) ++gnash_nested_damage_profile[2];
                return;
            }
            if (nestedDamage && sameTimelineTextPixels(*oldObject, *newObject)) {
                newObject->clear_invalidated();
                if (profileNested) ++gnash_nested_damage_profile[3];
                return;
            }
        }
        if (profileNested) ++gnash_nested_damage_profile[4];
        if (oldObject) oldObject->add_invalidated_bounds(*removedDamage, true);""")


def transform_axis_aligned_bounds(name, text):
    if name.name == "SWFRect.cpp":
        text = """#include <cstdint>
extern "C" {
extern volatile std::uint32_t gnash_axis_bounds_mode;
extern volatile std::uint32_t gnash_axis_bounds_profile[3];
}
""" + text
        start = text.index("SWFRect::expand_to_transformed_rect(")
        end = text.index("\n}", start) + 3
        section = text[start:end]
        section = replace_once(section, "    const std::int32_t x1 = r.get_x_min();", """    const auto mode = gnash_axis_bounds_mode;
    if (mode && !m.b() && !m.c()) {
        SWFRect source = r;
        m.transform(source);
        if (!source.is_null() && source.get_x_min() != SWFRect::rectNull) {
            expand_to_rect(source);
            if (mode == 2) ++gnash_axis_bounds_profile[2];
            return;
        }
    }

    const std::int32_t x1 = r.get_x_min();""")
        return text[:start] + section + text[end:]

    text = """#include <algorithm>
#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_axis_bounds_mode = 1;
volatile std::uint32_t gnash_axis_bounds_profile[3] = {};
}
""" + text
    text = replace_once(text, "} // anonymous namepace", """bool transformAxisBounds(const SWFMatrix& matrix, std::int32_t& x1, std::int32_t& y1,
                         std::int32_t& x2, std::int32_t& y2)
{
    const auto mode = gnash_axis_bounds_mode;
    if (!mode || matrix.b() || matrix.c()) return false;
    const bool translate = matrix.a() == 65536 && matrix.d() == 65536;
    const auto left = (translate ? x1 : multiplyFixed16(matrix.a(), x1)) + matrix.tx();
    const auto right = (translate ? x2 : multiplyFixed16(matrix.a(), x2)) + matrix.tx();
    // Corner expansion has special handling for the null-coordinate sentinel.
    if (left == SWFRect::rectNull || right == SWFRect::rectNull) return false;
    x1 = left; x2 = right;
    y1 = (translate ? y1 : multiplyFixed16(matrix.d(), y1)) + matrix.ty();
    y2 = (translate ? y2 : multiplyFixed16(matrix.d(), y2)) + matrix.ty();
    if (x1 > x2) std::swap(x1, x2);
    if (y1 > y2) std::swap(y1, y2);
    if (mode == 2) ++gnash_axis_bounds_profile[translate ? 0 : 1];
    return true;
}

} // anonymous namepace""")
    for signature, names, setter in (
            ("SWFMatrix::transform(geometry::Range2d<std::int32_t>& r) const",
             ("xmin", "ymin", "xmax", "ymax"), "setTo"),
            ("SWFMatrix::transform(SWFRect& r) const", ("x1", "y1", "x2", "y2"), "set_to_rect")):
        start = text.index(signature)
        end = text.index("\n}", start) + 3
        section = text[start:end]
        section = section.replace("    const std::int32_t", "    std::int32_t")
        arguments = ", ".join(names)
        section = replace_once(section, "    point p0(", f"""    if (transformAxisBounds(*this, {arguments})) {{
        r.{setter}({arguments});
        return;
    }}

    point p0(""")
        text = text[:start] + section + text[end:]
    return text


def reuse_axis_matrix_inverses(text):
    text = """#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_axis_matrix_mode = 1;
volatile std::uint32_t gnash_axis_matrix_profile[7] = {};
}
""" + text
    text = replace_once(text, "bool transformAxisBounds(const SWFMatrix& matrix,", """struct AxisInverse {
    std::int32_t sourceA;
    std::int32_t sourceD;
    std::int32_t inverseA;
    std::int32_t inverseD;
};

constexpr unsigned axisInverseCount = 64;
// The H1 scheduler is cooperative and matrix arithmetic cannot yield.
AxisInverse axisInverses[axisInverseCount] = {};

bool transformAxisBounds(const SWFMatrix& matrix,""")
    text = replace_once(text, """SWFMatrix::concatenate(const SWFMatrix& m)
{
    SWFMatrix t;""", """SWFMatrix::concatenate(const SWFMatrix& m)
{
    const auto mode = gnash_axis_matrix_mode;
    if (mode && !m._b && !m._c) {
        if (!_b && !_c && _a == 65536 && _d == 65536) {
            _a = m._a;
            _d = m._d;
            _tx += m._tx;
            _ty += m._ty;
            if (mode == 2) ++gnash_axis_matrix_profile[4];
            return;
        }
        if (m._a == 65536 && m._d == 65536) {
            concatenate_translation(m._tx, m._ty);
            if (mode == 2) ++gnash_axis_matrix_profile[4];
            return;
        }
        if (!_b && !_c) {
            // Preserve the rounding of each surviving fixed-point product.
            _tx += multiplyFixed16(_a, m._tx);
            _ty += multiplyFixed16(_d, m._ty);
            _a = multiplyFixed16(_a, m._a);
            _d = multiplyFixed16(_d, m._d);
            if (mode == 2) ++gnash_axis_matrix_profile[5];
            return;
        }
    }
    if (mode == 2) ++gnash_axis_matrix_profile[6];
    SWFMatrix t;""")
    return replace_once(text, """SWFMatrix::invert()
{
    const std::int64_t det = determinant();""", """SWFMatrix::invert()
{
    const auto mode = gnash_axis_matrix_mode;
    if (mode && !_b && !_c && (_a < -2 || _a > 2) && (_d < -2 || _d > 2)) {
        if (_a == 65536 && _d == 65536) {
            _tx = static_cast<std::int32_t>(0u - static_cast<std::uint32_t>(_tx));
            _ty = static_cast<std::int32_t>(0u - static_cast<std::uint32_t>(_ty));
            if (mode == 2) ++gnash_axis_matrix_profile[0];
            return *this;
        }
        const auto a = static_cast<std::uint32_t>(_a);
        const auto d = static_cast<std::uint32_t>(_d);
        const auto hash = (a * 0x9e3779b1u) ^ (d * 0x85ebca77u);
        auto& inverse = axisInverses[(hash ^ (hash >> 16)) & (axisInverseCount - 1)];
        if (inverse.sourceA != _a || inverse.sourceD != _d) {
            // Keep the general path's floating operation and truncation order.
            const auto det = static_cast<std::int64_t>(_a) * _d;
            const double dn = 65536.0 * 65536.0 / det;
            inverse = {_a, _d, static_cast<std::int32_t>(_d * dn), static_cast<std::int32_t>(_a * dn)};
            if (mode == 2) ++gnash_axis_matrix_profile[2];
        } else if (mode == 2) {
            ++gnash_axis_matrix_profile[1];
        }

        // Translation varies per placement. Apply it using the original rounding.
        _a = inverse.inverseA;
        _d = inverse.inverseD;
        _tx = static_cast<std::int32_t>(0u - static_cast<std::uint32_t>(multiplyFixed16(_tx, _a)));
        _ty = static_cast<std::int32_t>(0u - static_cast<std::uint32_t>(multiplyFixed16(_ty, _d)));
        return *this;
    }
    if (mode == 2) ++gnash_axis_matrix_profile[3];
    const std::int64_t det = determinant();""")


def simplify_property_reads(name, text):
    if name.name == "Property.h":
        return replace_once(text, "\tDSOTEXPORT as_value getValue(const as_object& this_ptr) const;",
            """\tDSOTEXPORT as_value getValue(const as_object& this_ptr) const;

    // A data property can be copied or inspected without invoking a getter.
    const as_value* plainValue() const { return boost::get<as_value>(&_bound); }""")

    text = """#include <algorithm>
#include <boost/optional.hpp>
#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_plain_property_mode = 1;
volatile std::uint32_t gnash_plain_property_profile[3] = {};
}
""" + text
    text = replace_once(text, """        _uri(uri),
        _visited{top},
        _iterations(0),
        _condition(std::move(cmp))
    {}""", """        _uri(uri),
        _iterations(0),
        _condition(std::move(cmp))
    {
        _visited[0] = top;
        if (!gnash_plain_property_mode) {
            std::fill(_visited + 1, _visited + inlinePrototypeCount, nullptr);
            _additionalVisited.emplace();
        }
    }""")
    text = replace_once(text, "    std::set<const as_object*> _additionalVisited;",
        "    boost::optional<std::set<const as_object*>> _additionalVisited;")
    text = replace_once(text, "    const ObjectURI& _uri;\n    static constexpr size_t inlinePrototypeCount = 8;",
        """    // Some callers pass an implicitly constructed URI. Keep it alive for
    // the whole prototype walk, including __resolve and getter fallback.
    ObjectURI _uri;
    static constexpr size_t inlinePrototypeCount = 8;""")
    text = replace_once(text, "        return _additionalVisited.insert(_object).second;", """        if (!_additionalVisited) {
            _additionalVisited.emplace();
            if (gnash_plain_property_mode == 2) ++gnash_plain_property_profile[2];
        }
        return _additionalVisited->insert(_object).second;""")

    start = text.index("as_object::get_member(const ObjectURI& uri, as_value* val)")
    end = text.index("as_object::get_super(", start)
    section = replace_once(text[start:end], """    try {
        *val = prop->getValue(*this);""", """    try {
        const auto mode = gnash_plain_property_mode;
        if (mode) {
            if (const auto* value = prop->plainValue()) {
                *val = *value;
                if (mode == 2) ++gnash_plain_property_profile[0];
                return true;
            }
        }
        *val = prop->getValue(*this);""")
    text = text[:start] + section + text[end:]
    return replace_once(text, "    const as_value& proto = prop->getValue(*this);", """    const auto mode = gnash_plain_property_mode;
    if (mode) {
        if (const auto* value = prop->plainValue()) {
            if (auto* object = value->get_object()) {
                if (mode == 2) ++gnash_plain_property_profile[1];
                return object;
            }
            if (value->is_undefined() || value->is_null()) {
                if (mode == 2) ++gnash_plain_property_profile[1];
                return nullptr;
            }
        }
    }
    const as_value& proto = prop->getValue(*this);""")


def profile_renderer(text):
    text = '#include "raster_profile.h"\n#include "stroke_cache.h"\n' + text
    text = replace_once(text, """    // renderer base
    std::unique_ptr<renderer_base> m_rbase;""", """    // Clipping resets these between draws while retaining their allocations.
    agg::rasterizer_compound_aa<agg::rasterizer_sl_clip_int> _fillRaster;
    agg::rasterizer_scanline_aa<> _strokeRaster;
    agg::span_allocator<agg::rgba8> _fillSpans;
    h1::StrokeCache _strokeCache;

    // renderer base
    std::unique_ptr<renderer_base> m_rbase;""")
    text = replace_once(text, "    ras_type rasc;  // flash-like renderer",
                        "    ras_type& rasc = _fillRaster;")
    text = replace_once(text, "    agg::span_allocator<agg::rgba8> alloc;  // span allocator (?)",
                        "    auto& alloc = _fillSpans;")
    text = replace_once(text, "    ras_type ras;  // anti alias",
                        "    ras_type& ras = _strokeRaster;")
    text = replace_once(text, """        SWFMatrix inv_stage_matrix = stage_matrix;
        inv_stage_matrix.invert();""",
        """        h1::RasterTimer timer(h1::prepare_styles);""")
    text = replace_once(text, """    dest.resize(paths.size());
    GnashToAggPath convert(0.05);""",
        """    h1::RasterTimer timer(h1::prepare_paths);
    dest.resize(paths.size());
    GnashToAggPath convert(0.05);""")
    text = replace_once(text, """    const float subpixel_offset = 0.5f;""",
        """    h1::RasterTimer timer(h1::prepare_paths);
    const float subpixel_offset = 0.5f;""")
    text = replace_once(text, """        // Copy paths for in-place transform
        paths_out = paths_in;""", """        h1::RasterTimer timer(h1::transform_paths);
        // Copy paths for in-place transform
        paths_out = paths_in;""")
    text = replace_once(text, """      // push paths to AGG
      const size_t pcount = paths.size();""", """      {
      h1::RasterTimer timer(h1::fill_edges);
      // push paths to AGG
      const size_t pcount = paths.size();""")
    text = replace_once(text, """      agg::render_scanlines_compound_layered(rasc, sl, rbase, alloc, sh);""",
        """      }
      h1::RasterTimer timer(h1::fill_scanlines);
      agg::render_scanlines_compound_layered(rasc, sl, rbase, alloc, sh);""")
    start = text.index("  void draw_outlines_impl(")
    finish = text.index("/// Draws the given polygon.", start)
    outlines = replace_once(text[start:finish], """        ras.add_path(stroke);""", """        {
          h1::RasterTimer timer(h1::stroke_edges);
          const auto outcome = _strokeCache.add(ras, this_path_agg, stroke);
          ++h1::gnash_raster_profile[h1::stroke_cache_hits + static_cast<unsigned>(outcome)];
        }""")
    outlines = replace_once(outlines, """        agg::render_scanlines(ras, sl, ren_sl);""",
        """        h1::RasterTimer timer(h1::stroke_scanlines);
        agg::render_scanlines(ras, sl, ren_sl);""")
    text = text[:start] + outlines + text[finish:]
    text = replace_once(text, """    const AlphaMasks::size_type mask_count = _alphaMasks.size();""",
        """    h1::RasterTimer timer(h1::mask_render);
    const AlphaMasks::size_type mask_count = _alphaMasks.size();""")
    return replace_once(text, """            clear_framebuffer(bounds, col);""",
        """            h1::RasterTimer timer(h1::background_clear);
            clear_framebuffer(bounds, col);""")


def prepare_vector_paths(name, text):
    if name.suffix == ".h":
        text = replace_once(text, "#include <vector>",
            "#include <memory>\n#include <vector>\n\nnamespace gnash { namespace h1 { struct DeviceGlyphBitmap; } }")
        text = replace_once(text, "class ShapeRecord\n{",
            """// Playback uses these path indices in their original SWF order.
struct PreparedShapePaths {
    std::uint32_t identity = 0;
    size_t edgeCount = 0;
    bool solidFills = false;
    std::vector<size_t> fills;
    std::vector<size_t> curvedFills;
    std::vector<size_t> strokes;
};

class ShapeRecord
{""")
        text = replace_once(text, "    ~ShapeRecord();", """    ~ShapeRecord();

    // Read an immutable shape and prepare its paths for rendering.
    void readSwf(SWFStream& in, SWF::TagType tag, movie_definition& m,
            const RunResources& r);
    void readEmbeddedGlyph(SWFStream& in, int swfVersion);""")
        text = replace_once(text, "    unsigned readStyleChange(", """    void readShape(SWFStream& in, SWF::TagType tag, int swfVersion,
            movie_definition* m, const RunResources* r);
    void preparePaths();

    unsigned readStyleChange(""")
        text = replace_once(text, """    void addSubshape(const Subshape& subshape) {""",
            """    const PreparedShapePaths* preparedPaths(size_t subshape) const {
        return subshape < _preparedPaths.size() ? &_preparedPaths[subshape] : nullptr;
    }

    const h1::DeviceGlyphBitmap* deviceGlyph() const { return _deviceGlyph.get(); }
    void setDeviceGlyph(std::shared_ptr<const h1::DeviceGlyphBitmap> glyph) { _deviceGlyph = glyph; }

    void addSubshape(const Subshape& subshape) {
        _deviceGlyph.reset();
        _preparedPaths.clear();""")
        return replace_once(text, "    Subshapes _subshapes;",
            """    Subshapes _subshapes;
    std::vector<PreparedShapePaths> _preparedPaths;
    std::shared_ptr<const h1::DeviceGlyphBitmap> _deviceGlyph;""")

    text = '#include "raster_profile.h"\n#include <utility>\n' + text
    text = replace_once(text, "    Path  current_path;\n", """    Path  current_path;

    const auto finishSubshape = [&] {
        Subshape stored;
        stored.fillStyles() = subshape.fillStyles();
        stored.lineStyles() = subshape.lineStyles();
        auto& paths = stored.paths();
        paths.reserve(subshape.paths().size());
        for (auto& path : subshape.paths()) {
            paths.emplace_back(path.ap.x, path.ap.y, path.m_fill0, path.m_fill1, path.m_line);
            // Parsed paths already own tightly sized edge arrays.
            paths.back().m_edges.swap(path.m_edges);
        }
        _subshapes.push_back(std::move(stored));
        subshape.clear();
    };
""")
    text = replace_once(text, """                    _subshapes.push_back(subshape);
                    subshape.clear();""", "                    finishSubshape();")
    text = replace_once(text, """                _subshapes.push_back(subshape);
                subshape.clear();""", "                finishSubshape();")
    text = replace_once(text, """    read(in, tag, m, r);
}""", """    readSwf(in, tag, m, r);
}

void ShapeRecord::readSwf(SWFStream& in, SWF::TagType tag, movie_definition& m,
        const RunResources& r)
{
    read(in, tag, m, r);
    preparePaths();
}

void ShapeRecord::readEmbeddedGlyph(SWFStream& in, int swfVersion)
{
    // Glyph records have no external fill or line style tables.
    readShape(in, SWF::DEFINEFONT2, swfVersion, nullptr, nullptr);
    preparePaths();
}

void ShapeRecord::preparePaths()
{
    // SWF definitions seal the parsed path layout. Graphics and
    // morph output use the ordinary mutable ShapeRecord path.
    static std::uint32_t nextPreparedIdentity = 0;
    _preparedPaths.resize(_subshapes.size());
    for (size_t s = 0; s < _subshapes.size(); ++s) {
        const auto& paths = static_cast<const Subshape&>(_subshapes[s]).paths();
        auto& prepared = _preparedPaths[s];
        const auto& fills = static_cast<const Subshape&>(_subshapes[s]).fillStyles();
        prepared.solidFills = std::all_of(fills.begin(), fills.end(),
            [](const FillStyle& style) { return boost::get<SolidFill>(&style.fill) != nullptr; });
        for (size_t i = 0; i < paths.size(); ++i) {
            const auto& path = paths[i];
            prepared.edgeCount += path.m_edges.size();
            if (path.m_fill0 || path.m_fill1) {
                prepared.fills.push_back(i);
                if (std::any_of(path.m_edges.begin(), path.m_edges.end(),
                        [](const Edge& edge) { return !edge.straight(); })) {
                    prepared.curvedFills.push_back(i);
                }
            }
            if (path.m_line) prepared.strokes.push_back(i);
        }
        prepared.identity = ++nextPreparedIdentity;
        ++h1::gnash_raster_profile[h1::prepared_subshapes];
        h1::gnash_raster_profile[h1::prepared_paths] += paths.size();
    }
}""")
    for begin in (
            "ShapeRecord::clear()\n{",
            "ShapeRecord::setLerp(const ShapeRecord& aa, const ShapeRecord& bb,\n"
            "        const double ratio)\n{"):
        text = replace_once(text, begin, begin + "\n    _deviceGlyph.reset();\n    _preparedPaths.clear();")
    text = replace_once(text, """ShapeRecord::read(SWFStream& in, SWF::TagType tag, movie_definition& m,
        const RunResources& r)
{""", """ShapeRecord::read(SWFStream& in, SWF::TagType tag, movie_definition& m,
        const RunResources& r)
{
    readShape(in, tag, m.get_version(), &m, &r);
}

void ShapeRecord::readShape(SWFStream& in, SWF::TagType tag, int swfVersion,
        movie_definition* m, const RunResources* r)
{
    _deviceGlyph.reset();
    _preparedPaths.clear();""")
    for name in ("Fill", "Line"):
        previous = f"read{name}Styles(subshape.{name.lower()}Styles(), in, tag, m, r);"
        if text.count(previous) != 2:
            raise ValueError(f"Shape {name.lower()} style parsing changed")
        text = text.replace(previous, previous.replace("m, r", "*m, *r"))
    text = replace_once(text, "it->computeBounds(m.get_version());", "it->computeBounds(swfVersion);")
    text = replace_once(text, "_paths, _lineStyles, m.get_version());", "_paths, _lineStyles, swfVersion);")
    return text


def use_prepared_paths(text):
    text = replace_once(text, "buildFilledCurves(AggPaths& dest, const GnashPaths& paths)",
        """buildFilledCurves(AggPaths& dest, const GnashPaths& paths,
        const SWF::PreparedShapePaths* prepared)""")
    text = replace_once(text, """    GnashToAggPath convert(0.05);
    for (size_t i = 0; i < paths.size(); ++i) {""", """    GnashToAggPath convert(0.05);
    if (prepared) {
        for (const auto index : prepared->curvedFills) convert.write(dest[index], paths[index]);
        return;
    }
    for (size_t i = 0; i < paths.size(); ++i) {""")
    text = replace_once(text, """    buildFilledCurves(agg_paths, paths);
 
    std::vector<FillStyle>""", """    const auto* prepared = shape.preparedPaths(0);
    buildFilledCurves(agg_paths, paths, prepared);

    std::vector<FillStyle>""")
    text = replace_once(text, "    draw_shape(paths, agg_paths, sh, false);",
        "    draw_shape(paths, agg_paths, sh, false, prepared ? &prepared->fills : nullptr);")
    text = replace_once(text, """        // check if the character needs to be rendered at all
        SWFRect cur_bounds;

        cur_bounds.expand_to_transformed_rect(xform.matrix, shape.getBounds());
                
        if (!bounds_in_clipping_area(cur_bounds.getRange()))
        {
            return; // no need to draw
        }

        for (const SWF::Subshape& subshape : shape.subshapes()) {""",
        """        {
            h1::RasterTimer timer(h1::shape_bounds);
            SWFRect bounds;
            bounds.expand_to_transformed_rect(xform.matrix, shape.getBounds());
            if (!bounds_in_clipping_area(bounds.getRange())) return;
        }
        select_clipbounds(shape.getBounds(), xform.matrix);

        const auto& subshapes = shape.subshapes();
        for (size_t s = 0; s < subshapes.size(); ++s) {
            const auto& subshape = subshapes[s];""")
    text = replace_once(text, """            // select ranges
            select_clipbounds(shape.getBounds(), xform.matrix);

            // render the DisplayObject's subshape.
            drawShape(fillStyles, lineStyles, paths, xform.matrix,
                      xform.colorTransform);
        }""", """            drawShape(fillStyles, lineStyles, paths, xform.matrix,
                      xform.colorTransform, shape.preparedPaths(s));
        }
        _clipbounds_selected.clear();""")
    text = replace_once(text, """        const SWFCxForm& cx)
    {

        bool have_shape, have_outline;

        analyzePaths(objpaths, have_shape, have_outline);""",
        """        const SWFCxForm& cx, const SWF::PreparedShapePaths* prepared)
    {
        bool have_shape, have_outline;
        if (prepared) {
            ++h1::gnash_raster_profile[h1::prepared_draws];
            have_shape = !prepared->fills.empty();
            have_outline = !prepared->strokes.empty();
        } else {
            analyzePaths(objpaths, have_shape, have_outline);
        }""")
    text = replace_once(text, """            buildPaths_rounded(agg_paths_rounded, paths, line_styles);""",
        """            buildPaths_rounded(agg_paths_rounded, paths, line_styles,
                               prepared ? &prepared->strokes : nullptr);""")
    text = replace_once(text, """            buildFilledCurves(agg_paths, paths);""",
        """            buildFilledCurves(agg_paths, paths, prepared);""")
    text = replace_once(text, """                draw_shape(paths, agg_paths, sh, true);""",
        """                draw_shape(paths, agg_paths, sh, true, prepared ? &prepared->fills : nullptr);""")
    text = replace_once(text, """                draw_outlines(paths, agg_paths_rounded,
                        line_styles, cx, mat);
            }

        // Clear selected clipbounds to ease debugging 
        _clipbounds_selected.clear();""",
        """                draw_outlines(paths, agg_paths_rounded, line_styles, cx, mat,
                              prepared ? &prepared->strokes : nullptr);
            }""")
    text = replace_once(text, """    const GnashPaths& paths, const std::vector<LineStyle>& line_styles)
  {""",
        """    const GnashPaths& paths, const std::vector<LineStyle>& line_styles,
    const std::vector<size_t>* indices)
  {""")
    text = replace_once(text, """    for (size_t pno=0; pno<pcount; ++pno) {
      
      const Path& this_path = paths[pno];""",
        """    const size_t count = indices ? indices->size() : pcount;
    for (size_t i = 0; i < count; ++i) {
      const size_t pno = indices ? (*indices)[i] : i;
      const Path& this_path = paths[pno];""")
    text = replace_once(text, """    StyleHandler& sh, bool even_odd) {""",
        """    StyleHandler& sh, bool even_odd, const std::vector<size_t>* indices) {""")
    if text.count("sh, even_odd, sl);") != 2:
        raise ValueError("Unexpected AGG fill scanline callers")
    text = text.replace("sh, even_odd, sl);", "sh, even_odd, sl, indices);")
    text = replace_once(text, """    StyleHandler& sh, bool even_odd, scanline_type& sl) {""",
        """    StyleHandler& sh, bool even_odd, scanline_type& sl,
    const std::vector<size_t>* indices) {""")
    text = replace_once(text, """      const size_t pcount = paths.size();
  
      for (size_t pno=0; pno<pcount; ++pno) {""",
        """      const size_t pcount = indices ? indices->size() : paths.size();
      for (size_t i = 0; i < pcount; ++i) {
        const size_t pno = indices ? (*indices)[i] : i;""")
    start = text.index("  void draw_outlines(")
    finish = text.index("/// Draws the given polygon.", start)
    outlines = text[start:finish]
    outlines = replace_once(outlines, """    const SWFMatrix& linestyle_matrix) {""",
        """    const SWFMatrix& linestyle_matrix, const std::vector<size_t>* indices) {""")
    if outlines.count("line_styles, cx, linestyle_matrix, sl);") != 2:
        raise ValueError("Unexpected AGG outline scanline callers")
    outlines = outlines.replace("line_styles, cx, linestyle_matrix, sl);",
                                "line_styles, cx, linestyle_matrix, sl, indices);")
    outlines = replace_once(outlines, """    const SWFMatrix& linestyle_matrix, scanline_type& sl) {""",
        """    const SWFMatrix& linestyle_matrix, scanline_type& sl,
    const std::vector<size_t>* indices) {""")
    outlines = replace_once(outlines, """      for (size_t pno=0, pcount=paths.size(); pno<pcount; ++pno) {""",
        """      const size_t count = indices ? indices->size() : paths.size();
      for (size_t i = 0; i < count; ++i) {
        const size_t pno = indices ? (*indices)[i] : i;""")
    text = text[:start] + outlines + text[finish:]
    return replace_once(text, """  void select_clipbounds(const SWFRect& objectBounds, const SWFMatrix& source_mat)
  {""", """  void select_clipbounds(const SWFRect& objectBounds, const SWFMatrix& source_mat)
  {
    h1::RasterTimer timer(h1::select_bounds);""")


def cache_projections(text):
    text = '#include "projection_cache.h"\n' + text
    text = replace_once(text, """        GnashPaths paths;
        apply_matrix_to_path(objpaths, paths, mat);""",
        """        GnashPaths scratch;
        SWFMatrix projection = _pathStageMatrix;
        projection.concatenate(mat);
        const GnashPaths& paths = _projections.resolve(
            prepared ? prepared->identity : 0, prepared ? prepared->edgeCount : 0,
            projection, objpaths, scratch);""")
    start = text.index("        SWFMatrix mat;", text.index("    void apply_matrix_to_path("))
    end = text.index("    }", start)
    text = text[:start] + """        SWFMatrix projection = _pathStageMatrix;
        projection.concatenate(source_mat);
        h1::ProjectionCache::project(projection, paths_in, paths_out);
""" + text[end:]
    for statement in ("    stage_matrix.set_scale(new_xscale/20.0f, new_yscale/20.0f);",
                      "    stage_matrix.set_translation(xoff, yoff);"):
        text = replace_once(text, statement, statement + "\n    updatePathStageMatrix();")
    text = replace_once(text, """  virtual unsigned int getBytesPerPixel() const {""", """  void updatePathStageMatrix()
  {
    _pathStageMatrix.set_identity();
    _pathStageMatrix.concatenate_scale(20.0, 20.0);
    _pathStageMatrix.concatenate(stage_matrix);
  }

  virtual unsigned int getBytesPerPixel() const {""")
    return replace_once(text, """    gnash::SWFMatrix stage_matrix;  // conversion from TWIPS to pixels""",
        """    gnash::SWFMatrix stage_matrix;  // conversion from TWIPS to pixels
    SWFMatrix _pathStageMatrix;
    h1::ProjectionCache _projections;""")


def skip_equivalent_shape(text):
    text = replace_once(text, '#include "DisplayList.h"',
                        '#include "DisplayList.h"\n#include "Shape.h"\n#include "raster_profile.h"')
    text = replace_once(text, "void\nDisplayList::replaceDisplayObject(", """namespace {

bool hasMaskRelationship(const DisplayObject* object)
{
    return object && (object->isMaskLayer() || object->isDynamicMask() || object->getMask());
}

bool sameTimelineShapePixels(const DisplayObject& oldObject, const DisplayObject& newObject)
{
    const auto* oldShape = dynamic_cast<const Shape*>(&oldObject);
    const auto* newShape = dynamic_cast<const Shape*>(&newObject);
    return oldShape && newShape && !oldObject.invalidated() &&
        oldShape->hasSameDefinition(*newShape) &&
        oldObject.visible() == newObject.visible() && oldObject.getBlendMode() == newObject.getBlendMode() &&
        !hasMaskRelationship(&oldObject) && !hasMaskRelationship(&newObject) &&
        getMatrix(oldObject) == getMatrix(newObject) && getCxForm(oldObject) == getCxForm(newObject);
}

}

void
DisplayList::replaceDisplayObject(""")
    start = text.index("void\nDisplayList::replaceDisplayObject(")
    finish = text.index("// Updates the transform properties", start)
    section = text[start:finish]
    section = replace_once(section, "    ch->set_invalidated();\n", "")
    section = replace_once(section, "        _charsByDepth.insert(it, ch);",
                           "        ch->set_invalidated();\n        _charsByDepth.insert(it, ch);")
    section = replace_once(section, """        // remember bounds of old char
        oldch->add_invalidated_bounds(old_ranges, true);""", """        const bool samePixels = sameTimelineShapePixels(*oldch, *ch);
        if (samePixels) {
            ch->clear_invalidated();
            ++h1::gnash_raster_profile[h1::same_shape_replacements];
        } else {
            ch->set_invalidated();
            oldch->add_invalidated_bounds(old_ranges, true);
        }""")
    section = replace_once(section, "        ch->extend_invalidated_bounds(old_ranges);",
                           "        if (!samePixels) ch->extend_invalidated_bounds(old_ranges);")
    text = text[:start] + section + text[finish:]
    # A default deque allocates even for the common case with no active mask.
    text = text.replace("std::stack<int> clipDepthStack", "std::vector<int> clipDepthStack")
    text = text.replace("clipDepthStack.top()", "clipDepthStack.back()")
    text = text.replace("clipDepthStack.pop()", "clipDepthStack.pop_back()")
    return text.replace("clipDepthStack.push(", "clipDepthStack.push_back(")


def local_rewind_damage(name, text):
    if name.suffix == ".h":
        if name.name == "DisplayList.h":
            return replace_once(text,
                """    /// Call set_invalidated on the given DisplayObject if this list changes
    ///
	void mergeDisplayList(DisplayList& newList, DisplayObject& o);""",
                """    /// If supplied, removedDamage retains the old screen regions until display.
    void mergeDisplayList(DisplayList& newList, DisplayObject& o,
                          InvalidatedRanges* removedDamage);""")
        text = replace_once(text, "    void remove_display_object(int depth, int /*id*/);",
            """    void remove_display_object(int depth, int /*id*/);
    void remove_display_object(int depth, DisplayList& dlist);""")
        text = replace_once(text, "    void restoreDisplayList(size_t targetFrame);",
            """    void restoreDisplayList(size_t targetFrame);
    bool usesLocalRewindDamage() const;""")
        return replace_once(text, "    DynamicShape _drawable;", """    DynamicShape _drawable;
    InvalidatedRanges _rewindRemovedDamage;""")
    if name.name == "RemoveObjectTag.cpp":
        return replace_once(text, """    m->set_invalidated();
    dlist.removeDisplayObject(_depth);""", "    m->remove_display_object(_depth, dlist);")
    if name.name == "MovieClip.cpp":
        text = replace_once(text, "void\nMovieClip::restoreDisplayList(size_t tgtFrame)",
            """bool
MovieClip::usesLocalRewindDamage() const
{
    return gnash_local_rewind_damage && this == get_root() && !parent() &&
        !isMaskLayer() && !isDynamicMask() && !getMask();
}

void
MovieClip::restoreDisplayList(size_t tgtFrame)""")
        text = replace_once(text, "extern bool gnash_trace_root_rewind;",
            """extern bool gnash_trace_root_rewind;
extern bool gnash_local_rewind_damage;
extern volatile std::uint32_t gnash_local_script_remove;
extern volatile std::uint32_t gnash_script_remove_profile[2];
extern bool gnash_had_dynamic_mask;
extern volatile std::uint32_t gnash_rewind_damage_profile[3];""")
        text = replace_once(text, "    _displayList.mergeDisplayList(tmplist, *this);",
            """    _displayList.mergeDisplayList(tmplist, *this,
        usesLocalRewindDamage() ? &_rewindRemovedDamage : nullptr);""")
        text = replace_once(text, """    set_invalidated();
    dlist.removeDisplayObject(tag->getDepth());
}""", """    remove_display_object(tag->getDepth(), dlist);
}

void
MovieClip::remove_display_object(int depth, DisplayList& dlist)
{
    // The reconstruction list has never been displayed. Merge will account
    // for anything removed from the on-stage list.
    if (&dlist == &_displayList || !usesLocalRewindDamage()) set_invalidated();
    else ++gnash_rewind_damage_profile[2];
    dlist.removeDisplayObject(depth);
}""")
        text = replace_once(text, """MovieClip::remove_display_object(int depth, int)
{
    set_invalidated();
    _displayList.removeDisplayObject(depth);
}""", """MovieClip::remove_display_object(int depth, int)
{
    // A script can remove a small child directly from the root. Keep the
    // removed child's old damage even after the display list destroys it.
    if (gnash_local_script_remove && usesLocalRewindDamage() && !invalidated()) {
        auto* target = _displayList.getDisplayObjectAtDepth(depth);
        if (target && !gnash_had_dynamic_mask && !target->isMaskLayer()) {
            target->add_invalidated_bounds(_rewindRemovedDamage, true);
            set_child_invalidated();
            ++gnash_script_remove_profile[0];
        } else {
            set_invalidated();
            ++gnash_script_remove_profile[1];
        }
    } else {
        set_invalidated();
    }
    _displayList.removeDisplayObject(depth);
}""")
        text = replace_once(text, "    draw(renderer, xform);\n    clear_invalidated();",
            "    draw(renderer, xform);\n    _rewindRemovedDamage.setNull();\n    clear_invalidated();")
        text = replace_once(text, "    if (childInvalidated()) _displayList.omit_display();\n    clear_invalidated();",
            "    if (childInvalidated()) _displayList.omit_display();\n    _rewindRemovedDamage.setNull();\n    clear_invalidated();")
        return replace_once(text, "    _displayList.add_invalidated_bounds(ranges, force || invalidated());",
            "    ranges.add(_rewindRemovedDamage);\n    _displayList.add_invalidated_bounds(ranges, force || invalidated());")

    start = text.index("DisplayList::mergeDisplayList(")
    end = text.index("DisplayList::reinsertRemovedCharacter(", start)
    section = text[start:end]
    section = replace_once(section, """DisplayList::mergeDisplayList(DisplayList& newList, DisplayObject& o)
{
    testInvariant();""", """DisplayList::mergeDisplayList(DisplayList& newList, DisplayObject& o,
                              InvalidatedRanges* removedDamage)
{
    testInvariant();
    const auto markChange = [&](DisplayObject* oldObject, DisplayObject* newObject) {
        if (!removedDamage || o.invalidated() ||
                hasMaskRelationship(oldObject) || hasMaskRelationship(newObject)) {
            o.set_invalidated();
            return;
        }
        if (oldObject && newObject && oldObject->get_ratio() == newObject->get_ratio() &&
                sameTimelineShapePixels(*oldObject, *newObject)) {
            newObject->clear_invalidated();
            ++gnash_rewind_damage_profile[0];
            return;
        }
        if (oldObject) oldObject->add_invalidated_bounds(*removedDamage, true);
        if (newObject) newObject->set_invalidated();
        o.set_child_invalidated();
        ++gnash_rewind_damage_profile[1];
    };""")
    section = replace_once(section, """                    o.set_invalidated();
                    _charsByDepth.erase(itOldBackup);""", """                    markChange(chOld, nullptr);
                    _charsByDepth.erase(itOldBackup);""")
    section = replace_once(section, """                    o.set_invalidated();
                    _charsByDepth.insert(itOldBackup, *itNewBackup);""",
        """                    markChange(chOld, chNew);
                    _charsByDepth.insert(itOldBackup, *itNewBackup);""")
    section = replace_once(section, """            o.set_invalidated();
            _charsByDepth.insert(itOldBackup, *itNewBackup);""",
        """            markChange(nullptr, chNew);
            _charsByDepth.insert(itOldBackup, *itNewBackup);""")
    section = replace_once(section, """        o.set_invalidated();
        itOld = _charsByDepth.erase(itOld);""", """        markChange(chOld, nullptr);
        itOld = _charsByDepth.erase(itOld);""")
    section = replace_once(section, """        o.set_invalidated();
        _charsByDepth.insert(itOld, itNew, itNewEnd);""", """        if (!removedDamage) o.set_invalidated();
        else {
            for (auto it = itNew; it != itNewEnd && !o.invalidated(); ++it) {
                markChange(nullptr, *it);
            }
        }
        _charsByDepth.insert(itOld, itNew, itNewEnd);""")
    section = replace_once(section, """            o.set_invalidated();
            _charsByDepth.insert(it, *itNew);""", """            const int firstVisibleDepth = 1 + DisplayObject::removedDepthOffset -
                DisplayObject::staticDepthOffset;
            if (!removedDamage || depthNew >= firstVisibleDepth) o.set_invalidated();
            _charsByDepth.insert(it, *itNew);""")
    text = text[:start] + section + text[end:]
    return replace_once(text, '#include "raster_profile.h"', """#include "raster_profile.h"

extern "C" volatile std::uint32_t gnash_rewind_damage_profile[3];""")


def reuse_fill_buffers(text):
    text = replace_once(text, """    dest.resize(paths.size());
    GnashToAggPath convert(0.05);
    if (prepared) {
        for (const auto index : prepared->curvedFills) convert.write(dest[index], paths[index]);""",
        """    GnashToAggPath convert(0.05);
    if (prepared) {
        if (prepared->curvedFills.empty()) return;
        dest.resize(paths.size());
        for (const auto index : prepared->curvedFills) convert.write(dest[index], paths[index]);""")
    text = replace_once(text, """            convert.write(dest[i], path);""",
        """            if (dest.empty()) dest.resize(paths.size());
            convert.write(dest[i], path);""")
    start = text.index("  void draw_shape_impl(")
    end = text.index("  void draw_mask_shape(", start)
    fill = text[start:end]
    fill = replace_once(fill, """        agg::path_storage &this_path_agg = 
          const_cast<agg::path_storage&>(agg_paths[pno]);
        
        agg::conv_curve<agg::path_storage> curve(this_path_agg);        

""", "")
    fill = replace_once(fill, """        if (this_path_agg.total_vertices()) {
            rasc.add_path(curve);""",
        """        if (!agg_paths.empty() && agg_paths[pno].total_vertices()) {
            auto& path = const_cast<agg::path_storage&>(agg_paths[pno]);
            agg::conv_curve<agg::path_storage> curve(path);
            rasc.add_path(curve);""")
    text = text[:start] + fill + text[end:]
    text = replace_once(text, """    agg::span_allocator<agg::rgba8> _fillSpans;""",
        """    agg::span_allocator<agg::rgba8> _fillSpans;
    agg::scanline_u8 _scanline;
    agg::scanline_u8_am<agg::alpha_mask_gray8> _maskedScanline;""")
    for method in ("draw_shape", "draw_mask_shape", "draw_outlines"):
        start = text.index("  void " + method + "(")
        end = text.index("  template <class scanline_type>", start)
        section = text[start:end]
        section = replace_once(section, "      scanline_type sl;", "      auto& sl = _scanline;")
        mask = "_alphaMasks[mask_count - 2]" if method == "draw_mask_shape" else "_alphaMasks.back()"
        section = replace_once(section, f"      scanline_type sl({mask}.getMask());",
            f"      auto& sl = _maskedScanline;\n      sl.attach_mask({mask}.getMask());")
        if method == "draw_mask_shape":
            for scanline in ("agg::scanline_u8", "agg::scanline_u8_am<agg::alpha_mask_gray8>"):
                section = replace_once(section, f"      typedef {scanline} scanline_type;\n      \n", "")
        text = text[:start] + section + text[end:]
    return replace_once(text, """        for (size_t fno = 0; fno < fcount; ++fno) {
            const AddStyles st(stage_matrix, fillstyle_matrix, cx, sh,
                    _quality);
            boost::apply_visitor(st, FillStyles[fno].fill);""",
        """        const AddStyles st(stage_matrix, fillstyle_matrix, cx, sh, _quality);
        for (size_t fno = 0; fno < fcount; ++fno) {
            boost::apply_visitor(st, FillStyles[fno].fill);""")


def optimize_display_object_names(text):
    text = """#include <cstdint>
extern "C" {
extern bool gnash_fast_instance_names;
extern volatile std::uint32_t gnash_instance_name_profile[2];
}
""" + text
    text = replace_once(text, """    std::ostringstream ss;
    ss << "instance" << mr.nextUnnamedInstance();

    VM& vm = mr.getVM();
    return getURI(vm, ss.str(), true);""", """    VM& vm = mr.getVM();
    const auto instance = mr.nextUnnamedInstance();
    if (gnash_fast_instance_names) {
        ++gnash_instance_name_profile[0];
        return getURI(vm, "instance" + std::to_string(instance), true);
    }

    std::ostringstream ss;
    ss << "instance" << instance;
    return getURI(vm, ss.str(), true);""")
    return replace_once(text, """DisplayObject::getTarget() const
{

    // TODO:""", """DisplayObject::getTarget() const
{
    if (gnash_fast_instance_names) {
        ++gnash_instance_name_profile[1];
        string_table& strings = stage().getVM().getStringTable();
        const DisplayObject* top = this;
        std::size_t suffixBytes = 0;
        for (; top->parent(); top = top->parent()) {
            suffixBytes += 1 + top->get_name().toString(strings).size();
        }

        std::string target;
        if (dynamic_cast<const Movie*>(top) && top->get_depth() == staticDepthOffset) {
            target = "_level0";
        } else {
            // Preserve the original representation for other levels and
            // detached display objects.
            std::stringstream prefix;
            if (dynamic_cast<const Movie*>(top)) {
                prefix << "_level" << top->get_depth() - staticDepthOffset;
            } else {
                prefix << "<no parent, depth" << top->get_depth() << ">";
            }
            target = prefix.str();
        }

        std::size_t offset = target.size() + suffixBytes;
        target.resize(offset);
        for (const DisplayObject* child = this; child != top; child = child->parent()) {
            const auto& name = child->get_name().toString(strings);
            offset -= name.size();
            std::copy(name.begin(), name.end(), target.begin() + offset);
            target[--offset] = '.';
        }
        return target;
    }

    // TODO:""")


def pack_movie_characters(name, text):
    if name.suffix == ".h":
        text = replace_once(text, '#include "Movie.h" // for inheritance',
            '#include "character_states.h"\n#include "Movie.h" // for inheritance')
        return replace_once(text, "Characters _characters;", """Characters _characters;
    h1::CharacterStates _packedCharacters;""")

    text = """#include <cstdint>
extern "C" {
extern bool gnash_packed_characters;
extern volatile std::uint32_t gnash_character_profile[4];
}
""" + text
    text = replace_once(text, """    Characters::iterator it = _characters.find(id);
    if (it == _characters.end()) return nullptr;""", """    if (gnash_packed_characters) {
        ++gnash_character_profile[3];
        if (!_packedCharacters.contains(id)) return nullptr;
    } else if (_characters.find(id) == _characters.end()) {
        return nullptr;
    }""")
    text = replace_once(text, """    _characters.insert(std::make_pair(id, false));""",
        """    if (gnash_packed_characters) {
        ++gnash_character_profile[0];
        if (!_packedCharacters.add(id)) ++gnash_character_profile[1];
    } else {
        _characters.insert(std::make_pair(id, false));
    }""")
    return replace_once(text, """    Characters::iterator it = _characters.find(cid);
    if (it == _characters.end()) {
        IF_VERBOSE_MALFORMED_SWF(
            log_swferror(_("Attempt to perform initialized for a character %s "
                           "that does not exist (either not exported or not defined)"),
                cid);
        );
        return false;
    }
    if (it->second) return false;
    it->second = true;
    return true;""", """    if (gnash_packed_characters) {
        ++gnash_character_profile[2];
        const auto state = _packedCharacters.initialize(cid);
        if (state != h1::CharacterStates::State::unknown) {
            return state == h1::CharacterStates::State::known;
        }
    } else {
        auto it = _characters.find(cid);
        if (it != _characters.end()) {
            if (it->second) return false;
            it->second = true;
            return true;
        }
    }

    IF_VERBOSE_MALFORMED_SWF(
        log_swferror(_("Attempt to perform initialized for a character %s "
                       "that does not exist (either not exported or not defined)"),
            cid);
    );
    return false;""")


def cache_fill_coverage(text):
    text = """#include "fill_coverage_cache.h"
extern "C" {
volatile std::uint32_t gnash_rejected_fill_groups = 0;
extern bool gnash_packed_fill_spans;
}
""" + text
    text = replace_once(text, "typedef std::vector<agg::path_storage> AggPaths;",
        """typedef std::vector<agg::path_storage> AggPaths;
using ClipSelection = std::vector<const geometry::Range2d<int>*>;""")
    text = replace_once(text, """        GnashPaths scratch;
        SWFMatrix projection = _pathStageMatrix;
        projection.concatenate(mat);
        const GnashPaths& paths = _projections.resolve(
            prepared ? prepared->identity : 0, prepared ? prepared->edgeCount : 0,
            projection, objpaths, scratch);""",
        """        h1::ProjectionCache::Projection scratch;
        SWFMatrix projection = _pathStageMatrix;
        projection.concatenate(mat);
        const auto& projected = _projections.resolve(
            prepared ? prepared->identity : 0, prepared ? prepared->edgeCount : 0,
            projection, objpaths, scratch);
        const auto& paths = projected.paths;""")
    text = replace_once(text, """    agg::span_allocator<agg::rgba8> _fillSpans;""",
        """    agg::span_allocator<agg::rgba8> _fillSpans;
    agg::scanline_p8 _packedFillLine;
    h1::FillCoverageCache _fillCoverage;
    ClipSelection _fillClips;""")
    text = replace_once(text, """        AggPaths agg_paths;    
        AggPaths agg_paths_rounded;""", """        const ClipSelection* fillClips = nullptr;
        if (have_shape && _alphaMasks.empty() && !projected.fillBounds.isNull()) {
            _fillClips.clear();
            for (const auto* clip : _clipbounds_selected) {
                if (clip->intersects(projected.fillBounds)) _fillClips.push_back(clip);
            }
            h1::gnash_raster_profile[h1::fill_clip_rejected] +=
                _clipbounds_selected.size() - _fillClips.size();
            fillClips = &_fillClips;
            have_shape = !_fillClips.empty();
            if (!have_shape) ++gnash_rejected_fill_groups;
        }
        if (!have_shape && !have_outline) return;

        AggPaths agg_paths;
        AggPaths agg_paths_rounded;""")
    text = replace_once(text, """                draw_shape(paths, agg_paths, sh, true, prepared ? &prepared->fills : nullptr);""",
        """                const auto identity = prepared && prepared->edgeCount <= 128 ? prepared->identity : 0;
                draw_shape(paths, agg_paths, sh, true, prepared ? &prepared->fills : nullptr,
                           identity, &projection, &projected.fillBounds, fillClips);""")
    text = replace_once(text, """    StyleHandler& sh, bool even_odd, const std::vector<size_t>* indices) {""",
        """    StyleHandler& sh, bool even_odd, const std::vector<size_t>* indices,
    std::uint32_t identity = 0, const SWFMatrix* projection = nullptr,
    const geometry::Range2d<int>* fillBounds = nullptr,
    const ClipSelection* fillClips = nullptr) {""")
    plain = """      draw_shape_impl<scanline_type> (paths, agg_paths, 
        sh, even_odd, sl, indices);"""
    assert text.count(plain) == 2
    off = text.index(plain)
    text = (text[:off] + plain.replace("sl, indices)", "sl, indices, identity, projection, fillBounds, fillClips)")
            + text[off + len(plain):])
    text = replace_once(text, """    const std::vector<size_t>* indices) {
    /*
    Fortunately, AGG""", """    const std::vector<size_t>* indices, std::uint32_t identity = 0,
    const SWFMatrix* projection = nullptr, const geometry::Range2d<int>* fillBounds = nullptr,
    const ClipSelection* fillClips = nullptr) {
    /*
    Fortunately, AGG""")
    start = text.index("  void draw_shape_impl(")
    end = text.index("  } // draw_shape_impl", start)
    section = text[start:end]
    section = replace_once(section, """    for (const geometry::Range2d<int>* bounds : _clipbounds_selected) {

      applyClipBox<ras_type> (rasc, *bounds);
      
      {""", """    const auto& selected = fillClips ? *fillClips : _clipbounds_selected;
    const bool hasBounds = fillBounds && !fillBounds->isNull();
    for (const auto* bounds : selected) {
      auto feed = [&] {
      applyClipBox<ras_type> (rasc, *bounds);""")
    section = replace_once(section, """      }
      h1::RasterTimer timer(h1::fill_scanlines);
      agg::render_scanlines_compound_layered(rasc, sl, rbase, alloc, sh);""", """      };
      auto blend = [&](auto& raster) {
        h1::RasterTimer timer(h1::fill_scanlines);
        constexpr bool nativeUnmasked = std::is_same<scanline_type, agg::scanline_u8>::value &&
            std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value;
        auto* packed = nativeUnmasked && gnash_packed_fill_spans ? &_packedFillLine : nullptr;
        agg::render_scanlines_compound_layered(raster, sl, rbase, alloc, sh, packed);
      };
      h1::FillCoverageCache::Key key{};
      if (identity && projection) {
        const bool unclipped = hasBounds && bounds->contains(*fillBounds);
        if (unclipped) ++h1::gnash_raster_profile[h1::fill_coverage_normalized];
        // The on-screen clip always has a nonnegative left coordinate.
        key = {{static_cast<std::int32_t>(identity), projection->a(), projection->b(),
                projection->c(), projection->d(), projection->tx(), projection->ty(),
                unclipped ? -1 : bounds->getMinX(), unclipped ? 0 : bounds->getMinY(),
                unclipped ? 0 : bounds->getMaxX(), unclipped ? 0 : bounds->getMaxY(), even_odd}};
      }
      _fillCoverage.draw(key, rasc, feed, blend);""")
    return text[:start] + section + text[end:]


def paint_bitmap_rectangles(text):
    text = """#include "bitmap_rectangle.h"
extern "C" {
volatile std::uint32_t gnash_bitmap_rectangle_mode = 1;
volatile std::uint32_t gnash_bitmap_rectangle_profile[3] = {};
volatile std::uint32_t gnash_rectangle_columns_mode = 1;
volatile std::uint32_t gnash_rectangle_columns_profile[3] = {};
}
""" + text
    start = text.index("  void draw_shape_impl(")
    end = text.index("  } // draw_shape_impl", start)
    section = text[start:end]
    section = replace_once(section, """    const bool hasBounds = fillBounds && !fillBounds->isNull();
    for (const auto* bounds : selected) {
      auto feed = [&] {""", """    const bool hasBounds = fillBounds && !fillBounds->isNull();
    constexpr bool nativeUnmasked = std::is_same<scanline_type, agg::scanline_u8>::value &&
        std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value;
    const auto rectangleMode = nativeUnmasked ? gnash_bitmap_rectangle_mode : 0u;
    h1::MaskRectangle bitmapRectangle;
    unsigned bitmapStyle = 0;
    bool paintRectangle = false;
    if (rectangleMode && (indices ? indices->size() : paths.size()) == 1) {
        const auto& path = paths[indices ? indices->front() : 0];
        if (h1::getMaskRectangle(path, bitmapRectangle)) {
            bitmapStyle = static_cast<unsigned>(path.m_fill0 ? path.m_fill0 : path.m_fill1) - 1;
            paintRectangle = sh.isBitmap(bitmapStyle);
        }
    }

    for (const auto* bounds : selected) {
      if (paintRectangle) {
        const h1::PixelMaskRectangle clip{bounds->getMinX(), bounds->getMinY(),
                                          bounds->getMaxX() + 1, bounds->getMaxY() + 1};
        if (clip.left >= rbase.xmin() && clip.top >= rbase.ymin() &&
                clip.right - 1 <= rbase.xmax() && clip.bottom - 1 <= rbase.ymax()) {
            h1::RasterTimer timer(h1::fill_scanlines);
            agg::rgba8 colors[32];
            const auto columnMode = gnash_rectangle_columns_mode;
            h1::TiledRgbRectangleColumns columns;
            if (columnMode == 2) columns.profile = gnash_rectangle_columns_profile;
            const auto drawSpan = [&](int x, int y, unsigned len, const std::uint8_t* covers) {
                if (!gnash_packed_fill_spans ||
                    !h1::blendPreparedBitmapRectangle(sh, rbase, x, y, len, covers, bitmapStyle,
                                                    columnMode ? &columns : nullptr, 0)) {
                    sh.generate_span(colors, x, y, len, bitmapStyle);
                    rbase.blend_color_hspan(x, y, len, colors, covers);
                }
                if (rectangleMode == 2) {
                    ++gnash_bitmap_rectangle_profile[1];
                    gnash_bitmap_rectangle_profile[2] += len;
                }
            };
            if (h1::paintBitmapRectangle(bitmapRectangle, clip, drawSpan)) {
                if (rectangleMode == 2) ++gnash_bitmap_rectangle_profile[0];
                continue;
            }
        }
      }
      auto feed = [&] {""")
    section = replace_once(section, """        constexpr bool nativeUnmasked = std::is_same<scanline_type, agg::scanline_u8>::value &&
            std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value;
""", "")
    return text[:start] + section + text[end:]


def cache_exact_fill_curves(text):
    text = """#include "exact_curve_cache.h"
#include <new>
extern "C" {
extern volatile std::uint32_t gnash_exact_curve_mode;
extern volatile std::uint32_t gnash_glyph_coverage_mode;
volatile std::uint32_t gnash_exact_curve_profile[6] = {};
}
""" + text
    start = text.index("  void draw_shape_impl(")
    end = text.index("  } // draw_shape_impl", start)
    fill = replace_once(text[start:end], """        if (curved) {
            {
                h1::RasterTimer prepare(h1::prepare_paths);
                curvePath.remove_all();
                GnashToAggPath(0.05).write(curvePath, this_path_gnash);
            }
            agg::conv_curve<agg::path_storage> curve(curvePath);
            rasc.add_path(curve);
        } else {""", """        if (curved) {
            const auto produceCurve = [&](auto consume) {
                {
                    h1::RasterTimer prepare(h1::prepare_paths);
                    curvePath.remove_all();
                    GnashToAggPath(0.05).write(curvePath, this_path_gnash);
                }
                agg::conv_curve<agg::path_storage> curve(curvePath);
                consume(curve);
            };
            const auto exactMode = gnash_exact_curve_mode;
            if (exactMode && curveIdentity && projection) {
                if (!_exactCurveCache && !_exactCurveCacheUnavailable) {
                    _exactCurveCache.reset(new (std::nothrow) h1::ExactCurveCache);
                    _exactCurveCacheUnavailable = !_exactCurveCache;
                }
                if (_exactCurveCache && _exactCurveCache->draw(rasc, curveIdentity, pno, *projection,
                        produceCurve, exactMode == 2 ? gnash_exact_curve_profile : nullptr)) continue;
            } else if (exactMode == 2) {
                ++gnash_exact_curve_profile[4];
            }
            produceCurve([&](auto& curve) { rasc.add_path(curve); });
        } else {""")
    text = text[:start] + fill + text[end:]
    text = replace_once(text, """    GnashPaths paths;
    apply_matrix_to_path(shape.subshapes().front().paths(), paths, mat);""", """    const auto* prepared = shape.preparedPaths(0);
    const auto identity = prepared ? prepared->identity : 0;
    const auto coverageIdentity = identity && gnash_glyph_coverage_mode && !m_drawing_mask &&
        _alphaMasks.empty() && prepared->edgeCount <= 128 ? identity : 0;
    SWFMatrix projection = _pathStageMatrix;
    projection.concatenate(mat);
    h1::ProjectionCache::Projection scratch;
    const auto& projected = _projections.resolve(coverageIdentity, prepared ? prepared->edgeCount : 0,
        projection, shape.subshapes().front().paths(), scratch);
    const auto& paths = projected.paths;""")
    text = replace_once(text, "    const auto* prepared = shape.preparedPaths(0);\n\n    std::vector<FillStyle>",
        "    std::vector<FillStyle>")
    text = replace_once(text, """    draw_shape(paths, prepared ? &prepared->curvedFills : nullptr, sh, false,
               prepared ? &prepared->fills : nullptr);""", """    draw_shape(paths, prepared ? &prepared->curvedFills : nullptr, sh, false,
               prepared ? &prepared->fills : nullptr, coverageIdentity, &projection,
               coverageIdentity ? &projected.fillBounds : nullptr, nullptr, nullptr, 128, identity);""")
    start = text.index("    /// Takes a path and translates it using the given SWFMatrix.")
    end = text.index("  // Version of buildPaths that uses rounded coordinates", start)
    text = text[:start] + text[end:]
    return replace_once(text, "    h1::FillCoverageCache _fillCoverage;", """    h1::FillCoverageCache _fillCoverage;
    bool _exactCurveCacheUnavailable = false;
    std::unique_ptr<h1::ExactCurveCache> _exactCurveCache;""")


def read_projected_curves(text):
    text = replace_once(text, "extern volatile std::uint32_t gnash_glyph_coverage_mode;", """extern volatile std::uint32_t gnash_glyph_coverage_mode;
extern volatile std::uint32_t gnash_direct_curve_mode;
volatile std::uint32_t gnash_direct_curve_paths = 0;""")
    text = replace_once(text, "// AGG uses 256 units per pixel.", """// AGG consumes the same commands and coordinates as GnashToAggPath, directly
// from the projected SWF edges rather than from a temporary vertex array.
class ProjectedCurveSource {
public:
    void attach(const Path& path) { path_ = &path; }

    void rewind(unsigned)
    {
        edge_ = 0;
        start_ = true;
        endpointPending_ = false;
    }

    unsigned vertex(double* x, double* y)
    {
        const auto point = [&](const auto& p) {
            *x = twipsToPixels(p.x) + 0.05;
            *y = twipsToPixels(p.y) + 0.05;
        };
        if (start_) {
            start_ = false;
            point(path_->ap);
            return agg::path_cmd_move_to;
        }
        if (edge_ == path_->m_edges.size()) return agg::path_cmd_stop;
        const auto& edge = path_->m_edges[edge_];
        if (endpointPending_) {
            endpointPending_ = false;
            ++edge_;
            point(edge.ap);
            return agg::path_cmd_curve3;
        }
        if (edge.straight()) {
            ++edge_;
            point(edge.ap);
            return agg::path_cmd_line_to;
        }
        endpointPending_ = true;
        point(edge.cp);
        return agg::path_cmd_curve3;
    }

private:
    const Path* path_ = nullptr;
    std::size_t edge_ = 0;
    bool start_ = true;
    bool endpointPending_ = false;
};

// AGG uses 256 units per pixel.""")
    text = replace_once(text, "            const auto produceCurve = [&](auto consume) {", """            const auto produceCurve = [&](auto consume) {
                const auto directMode = gnash_direct_curve_mode;
                if (directMode) {
                    if (directMode == 2) ++gnash_direct_curve_paths;
                    _projectedCurveSource.attach(this_path_gnash);
                    consume(_projectedCurve);
                    return;
                }""")
    return replace_once(text, "    std::unique_ptr<h1::ExactCurveCache> _exactCurveCache;", """    std::unique_ptr<h1::ExactCurveCache> _exactCurveCache;
    ProjectedCurveSource _projectedCurveSource;
    agg::conv_curve<ProjectedCurveSource> _projectedCurve{_projectedCurveSource};""")


def draw_direct_bitmap_shapes(name, text):
    if name.name == "Renderer_agg_style.h":
        start = text.index("        // Smoothing policy:")
        end = text.index("        const bool tiled", start)
        policy = text[start:end].replace("_quality", "quality")
        text = text[:start] + "        const bool smooth = bitmapSmoothing(f, _quality);\n" + text[end:]
        return replace_once(text, "    void operator()(const BitmapFill& f) const {", """    static bool bitmapSmoothing(const BitmapFill& f, Quality quality)
    {
""" + policy + """        return smooth;
    }

    void operator()(const BitmapFill& f) const {""")

    text = """#include <cstdint>
extern "C" {
volatile std::uint32_t gnash_direct_rect_style_mode = 1;
volatile std::uint32_t gnash_direct_rect_style_profile[3] = {};
volatile std::uint32_t gnash_tiled_rgb_packed_mode = 1;
volatile std::uint32_t gnash_tiled_rgb_packed_profile[5] = {};
}
""" + text
    text = replace_once(text, "        // prepare fill styles\n        StyleHandler sh(_gradientTables);\n        if (have_shape) build_agg_styles(sh, FillStyles, mat, cx);",
        """        if (have_shape && drawDirectBitmapShape(FillStyles, paths, prepared, mat, cx, fillClips)) {
            have_shape = false;
        }""")
    text = replace_once(text, """            if (have_shape) {
                const auto identity = prepared && prepared->edgeCount <= 128 ? prepared->identity : 0;""",
        """            if (have_shape) {
                StyleHandler sh(_gradientTables);
                build_agg_styles(sh, FillStyles, mat, cx);
                const auto identity = prepared && prepared->edgeCount <= 128 ? prepared->identity : 0;""")
    text = replace_once(text, "    /// Takes a path and translates it using the given SWFMatrix.", """    bool drawDirectBitmapShape(const std::vector<FillStyle>& fills, const GnashPaths& paths,
        const SWF::PreparedShapePaths* prepared, const SWFMatrix& placement,
        const SWFCxForm& cx, const ClipSelection* fillClips)
    {
        const auto mode = gnash_direct_rect_style_mode;
        if (!mode || !std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value || !_alphaMasks.empty() ||
                !gnash_packed_fill_spans || !gnash_bitmap_rectangle_mode || !gnash_direct_bitmap_mode ||
                fills.size() != 1 || cx != SWFCxForm() ||
                (prepared ? prepared->fills.size() : paths.size()) != 1) return false;
#ifdef GNASH_H1_DIAG_BITMAP_SPANS
        if (gnash_bitmap_span_mode < 3) return false;
#endif
        const auto cacheMode = gnash_tiled_bitmap_span_mode;
        if (!cacheMode) return false;
        const auto* fill = boost::get<BitmapFill>(&fills.front().fill);
        if (!fill || fill->type() != BitmapFill::TILED || AddStyles::bitmapSmoothing(*fill, _quality)) return false;

        const auto& path = paths[prepared ? prepared->fills.front() : 0];
        h1::MaskRectangle rectangle;
        if (path.m_fill0 > 1 || path.m_fill1 > 1 || !h1::getMaskRectangle(path, rectangle)) return false;
        // An uncut span at most 31 pixels wide can touch up to 32 pixel columns.
        if (rectangle.right - rectangle.left > (h1::TiledBitmapColumnCache::maxPixels - 1) * 20) return false;

        const auto& clips = fillClips ? *fillClips : _clipbounds_selected;
        auto& target = *m_rbase;
        for (const auto* bounds : clips) {
            if (bounds->getMinX() < std::max(0, target.xmin()) ||
                    bounds->getMinY() < std::max(0, target.ymin()) ||
                    bounds->getMaxX() > std::min(1023, target.xmax()) ||
                    bounds->getMaxY() > std::min(1024, target.ymax())) return false;
        }

        h1::HalfPixelBitmapMatrix fixed(0, 0, 0, 0, 0);
        agg::rendering_buffer buffer;
        {
            h1::RasterTimer timer(h1::prepare_styles);
            const auto* bitmap = dynamic_cast<const agg_bitmap_info*>(fill->bitmap());
            if (!bitmap || bitmap->disposed() || bitmap->get_bpp() != 24) return false;
            const unsigned width = bitmap->get_width(), height = bitmap->get_height();
            if (!width || width > 64 || (width & (width - 1)) || !height || (height & (height - 1))) return false;

            if (!_inverseBitmapStageValid) {
                _inverseBitmapStage = stage_matrix;
                _inverseBitmapStage.invert();
                _inverseBitmapStageValid = true;
            }
            SWFMatrix inversePlacement = placement;
            inversePlacement.invert();
            SWFMatrix matrix = fill->matrix();
            matrix.concatenate(inversePlacement);
            matrix.concatenate(_inverseBitmapStage);
            if (matrix.b() != 0) return false;
            fixed = h1::HalfPixelBitmapMatrix(matrix.a(), matrix.c(), matrix.d(), matrix.tx(), matrix.ty());
            h1::HorizontalBitmapCoordinates coordinates;
            if (!fixed.coordinates(0, 0, 1, coordinates)) return false;
            buffer.attach(bitmap->get_data(), width, height, bitmap->get_rowlen());
        }

        h1::RasterTimer timer(h1::fill_scanlines);
        agg::span_interpolator_linear<> line;
        const auto columnMode = gnash_rectangle_columns_mode;
        const auto packedMode = gnash_tiled_rgb_packed_mode;
        for (const auto* bounds : clips) {
            const h1::PixelMaskRectangle clip{bounds->getMinX(), bounds->getMinY(),
                                             bounds->getMaxX() + 1, bounds->getMaxY() + 1};
            h1::TiledRgbRectangleColumns columns;
            if (columnMode == 2) columns.profile = gnash_rectangle_columns_profile;
            const auto drawSpan = [&](int x, int y, unsigned len, const std::uint8_t* covers) {
                const bool drawn = h1::blendTiledRgbSpan<agg::pixfmt_bgra32_pre::cob_type>(target.ren().pix_ptr(x, y), covers,
                    x, y, len, buffer, line, fixed, tiledBitmapColumns,
                    cacheMode == 2 ? gnash_tiled_bitmap_span_profile : nullptr, columnMode ? &columns : nullptr,
                    packedMode != 0, packedMode == 2 ? gnash_tiled_rgb_packed_profile : nullptr);
                assert(drawn);
                (void)drawn;
                if (mode == 2) {
                    ++gnash_direct_rect_style_profile[1];
                    gnash_direct_rect_style_profile[2] += len;
                }
            };
            const bool drawn = h1::paintBitmapRectangle(rectangle, clip, drawSpan);
            assert(drawn);
            (void)drawn;
        }
        if (mode == 2) ++gnash_direct_rect_style_profile[0];
        return true;
    }

    /// Takes a path and translates it using the given SWFMatrix.""")
    text = replace_once(text, "    _pathStageMatrix.concatenate(stage_matrix);",
        "    _pathStageMatrix.concatenate(stage_matrix);\n    _inverseBitmapStageValid = false;")
    return replace_once(text, "    SWFMatrix _pathStageMatrix;",
        """    SWFMatrix _pathStageMatrix;
    SWFMatrix _inverseBitmapStage;
    bool _inverseBitmapStageValid = false;""")


def reuse_stroke_workspace(text):
    text = replace_once(text, "    h1::StrokeCache _strokeCache;",
        """    h1::StrokeCache _strokeCache;
    agg::path_storage _emptyStrokePath;
    agg::conv_curve<agg::path_storage> _strokeCurve{_emptyStrokePath};
    agg::conv_stroke<decltype(_strokeCurve)> _strokeGenerator{_strokeCurve};""")
    start = text.index("  void draw_outlines_impl(")
    end = text.index("  } // draw_outlines_impl", start)
    section = text[start:end]
    section = replace_once(section, """        agg::conv_curve< agg::path_storage > curve(this_path_agg); // to render curves
        agg::conv_stroke< agg::conv_curve < agg::path_storage > > 
          stroke(curve);  // to get an outline""", """        _strokeCurve.attach(this_path_agg);
        auto& stroke = _strokeGenerator;""")
    width_begin = section.index("        int thickness = lstyle.getThickness();")
    width_end = section.index("        // TODO: support endCapStyle", width_begin)
    section = section[:width_begin] + """        const int thickness = lstyle.getThickness();
        const bool scaleY = lstyle.scaleThicknessVertically();
        const bool scaleX = lstyle.scaleThicknessHorizontally();
        double width = 1.0;
        if (thickness && !scaleX && !scaleY) {
            width = twipsToPixels(thickness);
        } else if (thickness) {
            if (!scaleX || !scaleY) {
                LOG_ONCE(log_unimpl(_("Unidirectionally scaled strokes in AGG renderer "
                                     "(we'll scale by the scalable one)")));
            }
            width = std::max(1.0f, thickness * stroke_scale);
        }
        // A repeated width can reuse math_stroke's cached arc parameters.
        if (stroke.width() != width) stroke.width(width);

""" + section[width_end:]
    return text[:start] + section + "    _strokeCurve.attach(_emptyStrokePath);\n" + text[end:]


def reuse_mask_surfaces(text):
    text = '#include "mask_rectangle.h"\n' + text
    text = replace_once(text, """extern "C" {
volatile std::uint32_t gnash_rejected_fill_groups = 0;""",
        """enum MaskMetric { maskAllocations, maskReuses, maskClearedPixels, maskMetricCount };
extern "C" {
volatile std::uint32_t gnash_rejected_fill_groups = 0;
volatile std::uint32_t gnash_mask_profile[maskMetricCount] = {};
extern volatile std::uint32_t gnash_rect_mask_fast_path;
volatile std::uint32_t gnash_rect_mask_profile[2] = {};""")
    text = replace_once(text, "    Renderer& get_rbase() {",
        """    void recordWrites(int left, int top, int right, int bottom)
    {
        left = std::max(0, left);
        top = std::max(0, top);
        right = std::min(right, static_cast<int>(_rbuf.width()) - 1);
        bottom = std::min(bottom, static_cast<int>(_rbuf.height()) - 1);
        if (left > right || top > bottom) return;
        _written.expandTo(left, top);
        _written.expandTo(right, bottom);
    }

    std::uint32_t clearWrites()
    {
        if (_written.isNull()) return 0;
        clear(_written);
        const auto pixels = (_written.width() + 1) * (_written.height() + 1);
        _written.setNull();
        return pixels;
    }

    Renderer& get_rbase() {""")
    text = replace_once(text, "    std::unique_ptr<std::uint8_t[]> _buffer;",
        """    std::unique_ptr<std::uint8_t[]> _buffer;
    geometry::Range2d<int> _written;""")
    text = replace_once(text, """    xres    = x;
    yres    = y;""", """    if (xres != x || yres != y) _availableMasks.clear();
    xres    = x;
    yres    = y;""")
    text = replace_once(text, """        _alphaMasks.push_back(new AlphaMask(xres, yres));
        AlphaMask& new_mask = _alphaMasks.back();

        for (const auto& bounds : _clipbounds ) {
            new_mask.clear(bounds);
        }""", """        if (_availableMasks.empty()) {
            _alphaMasks.push_back(new AlphaMask(xres, yres));
            ++gnash_mask_profile[maskAllocations];
        } else {
            auto mask = _availableMasks.pop_back();
            gnash_mask_profile[maskClearedPixels] += mask->clearWrites();
            _alphaMasks.push_back(mask.release());
            ++gnash_mask_profile[maskReuses];
        }""")
    text = replace_once(text, """        assert(!_alphaMasks.empty());
        _alphaMasks.pop_back();""", """        assert(!_alphaMasks.empty());
        auto mask = _alphaMasks.pop_back();
        if (_availableMasks.size() < 4) _availableMasks.push_back(mask.release());""")
    text = replace_once(text, "    AlphaMasks _alphaMasks;",
        """    AlphaMasks _alphaMasks;
    AlphaMasks _availableMasks;""")
    text = replace_once(text, """    if (mask_count < 2) {""", """    if (mask_count == 1 && gnash_rect_mask_fast_path && paths.size() == 1) {
      auto& mask = _alphaMasks.back();
      h1::MaskRectangle rectangle;
      h1::PixelMaskRectangle pixels;
      if (h1::getMaskRectangle(paths.front(), rectangle) &&
          h1::paintMaskRectangle(mask.get_rbase(), rectangle, xres, yres, gnash_rect_mask_fast_path > 1, pixels)) {
        ++gnash_rect_mask_profile[0];
        if (pixels.left < pixels.right && pixels.top < pixels.bottom) {
          mask.recordWrites(pixels.left, pixels.top, pixels.right - 1, pixels.bottom - 1);
          gnash_rect_mask_profile[1] += (pixels.right - pixels.left) * (pixels.bottom - pixels.top);
        }
        return;
      }
    }
    if (mask_count < 2) {""")
    start = text.index("  void draw_mask_shape_impl(")
    end = text.index("  } // draw_mask_shape", start)
    section = text[start:end]
    section = replace_once(section, "    renderer_base& rbase = _alphaMasks.back().get_rbase();",
        """    auto& mask = _alphaMasks.back();
    renderer_base& rbase = mask.get_rbase();""")
    section = replace_once(section, "    agg::render_scanlines_compound_layered (rasc, sl, rbase, alloc, sh);",
        """    agg::render_scanlines_compound_layered(rasc, sl, rbase, alloc, sh);
    // The raster's cell bounds enclose every span written to this surface.
    mask.recordWrites(rasc.min_x(), rasc.min_y(), rasc.max_x(), rasc.max_y());""")
    return text[:start] + section + text[end:]


def sample_horizontal_bitmap_fills(text):
    text = """#include "bitmap_span.h"
#include "agg_renderer_base.h"
#include <type_traits>
extern "C" {
// 0 bypasses reuse; 2 also records spans and pixels for each outcome.
volatile std::uint32_t gnash_tiled_bitmap_span_mode = 1;
volatile std::uint32_t gnash_tiled_bitmap_span_profile[4] = {};
volatile std::uint32_t gnash_direct_bitmap_mode = 1;
volatile std::uint32_t gnash_direct_bitmap_profile[2] = {};
}

namespace {
gnash::h1::TiledBitmapColumnCache tiledBitmapColumns;
}

#ifdef GNASH_H1_DIAG_BITMAP_SPANS
extern "C" {
extern volatile std::uint32_t gnash_bitmap_span_mode;
extern volatile std::uint32_t gnash_bitmap_span_profile[8];
}
#endif
""" + text
    text = replace_once(text, "    virtual bool gradientRow(int, agg::rgba8&) { return false; }", """    virtual bool gradientRow(int, agg::rgba8&) { return false; }
    virtual bool isBitmap() const { return false; }
    virtual bool blendDirect(std::uint8_t*, const std::uint8_t*, int, int, unsigned,
                             h1::TiledRgbRectangleColumns*) { return false; }""")
    start = text.index("class BitmapStyle : public AggStyle")
    end = text.index("\n};", start)
    section = text[start:end]
    section = replace_once(section, "    m_cx(std::move(cx)),",
        """    m_horizontal(mat.b() == 0),
    m_fixedMatrix(mat.a(), mat.c(), mat.d(), mat.tx(), mat.ty()),
    m_hasColorTransform(cx != SWFCxForm()),
    m_cx(std::move(cx)),""")
    section = replace_once(section, "    // Color transform",
        """    const bool m_horizontal;
    const h1::HalfPixelBitmapMatrix m_fixedMatrix;
    const bool m_hasColorTransform;

    // Color transform""")
    section = replace_once(section, "    void generate_span(agg::rgba8* span, int x, int y, unsigned len)", """    bool isBitmap() const override { return true; }

    bool blendDirect(std::uint8_t* dest, const std::uint8_t* covers,
                     int x, int y, unsigned len, h1::TiledRgbRectangleColumns* rectangle) override
    {
        constexpr bool tiled = std::is_same<SourceType, agg::image_accessor_wrap<
            PixelFormat, agg::wrap_mode_repeat, agg::wrap_mode_repeat>>::value;
        constexpr bool rgbNearest = PixelFormat::pix_width == 3 &&
            std::is_same<Generator, agg::span_image_filter_rgb_nn<SourceType, Interpolator>>::value;
        if (!tiled || !rgbNearest || !m_horizontal || m_hasColorTransform) return false;
#ifdef GNASH_H1_DIAG_BITMAP_SPANS
        if (gnash_bitmap_span_mode < 3) return false;
#endif
        const auto cacheMode = gnash_tiled_bitmap_span_mode;
        if (!cacheMode) return false;
        return h1::blendTiledRgbSpan<agg::pixfmt_bgra32_pre::cob_type>(
            dest, covers, x, y, len, m_rbuf, m_interpolator, m_fixedMatrix,
            tiledBitmapColumns, cacheMode == 2 ? gnash_tiled_bitmap_span_profile : nullptr, rectangle);
    }

    void generate_span(agg::rgba8* span, int x, int y, unsigned len)""")
    section = replace_once(section, "        m_sg.generate(span, x, y, len);",
        """        constexpr bool clamped =
            std::is_same<SourceType, agg::image_accessor_clone<PixelFormat>>::value;
        constexpr bool tiled = std::is_same<SourceType, agg::image_accessor_wrap<
            PixelFormat, agg::wrap_mode_repeat, agg::wrap_mode_repeat>>::value;
        constexpr bool smooth =
            std::is_same<Generator, agg::span_image_filter_rgba_bilinear<SourceType, Interpolator>>::value ||
            std::is_same<Generator, agg::span_image_filter_rgb_bilinear<SourceType, Interpolator>>::value;
        constexpr bool nearest =
            std::is_same<Generator, agg::span_image_filter_rgba_nn<SourceType, Interpolator>>::value ||
            std::is_same<Generator, agg::span_image_filter_rgb_nn<SourceType, Interpolator>>::value;
        const unsigned width = m_rbuf.width(), height = m_rbuf.height();
        const bool tiledPowerOfTwo = tiled && !(width & (width - 1u)) && !(height & (height - 1u));
        const bool eligible = (clamped || tiledPowerOfTwo) && (smooth || nearest) &&
            m_horizontal && width && height;
#ifdef GNASH_H1_DIAG_BITMAP_SPANS
        const auto mode = gnash_bitmap_span_mode;
        if (mode) {
            ++gnash_bitmap_span_profile[0];
            gnash_bitmap_span_profile[1] += len;
            if (eligible) {
                ++gnash_bitmap_span_profile[2];
                gnash_bitmap_span_profile[3] += len;
                if (smooth) {
                    ++gnash_bitmap_span_profile[4];
                    gnash_bitmap_span_profile[5] += len;
                }
            }
        }
        const bool direct = mode >= 2;
        const auto* fixed = mode >= 3 ? &m_fixedMatrix : nullptr;
#else
        constexpr bool direct = true;
        const auto* fixed = &m_fixedMatrix;
#endif
        if (direct && eligible) {
            // The styles above keep the generator's default half-pixel offset.
            const auto cacheMode = tiled && !smooth ? gnash_tiled_bitmap_span_mode : 0u;
            const bool fixedUsed = h1::sampleHorizontalBitmap<PixelFormat::pix_width, smooth, tiled>(
                span, x, y, len, m_rbuf, m_interpolator, m_sg, fixed,
                cacheMode ? &tiledBitmapColumns : nullptr,
                cacheMode == 2 ? gnash_tiled_bitmap_span_profile : nullptr);
#ifdef GNASH_H1_DIAG_BITMAP_SPANS
            if (fixedUsed) {
                ++gnash_bitmap_span_profile[6];
                gnash_bitmap_span_profile[7] += len;
            }
#else
            (void)fixedUsed;
#endif
        } else {
            m_sg.generate(span, x, y, len);
        }""")
    section = replace_once(section, """        const bool transform = (m_cx != SWFCxForm());

        for (size_t i = 0; i < len; ++i) {
            // We must always do this because dynamic bitmaps (BitmapData)
            // can have any values. Loaded bitmaps are handled when loaded.
            span->r = std::min(span->r, span->a);
            span->g = std::min(span->g, span->a);
            span->b = std::min(span->b, span->a);
            if (transform) {""", """        // Both RGB generators always produce alpha 255. Only generators
        // that can produce lower alpha need to normalize dynamic bitmap data.
        constexpr bool normalizeAlpha = PixelFormat::pix_width != 3 || !(smooth || nearest);
        if (!normalizeAlpha && !m_hasColorTransform) return;
        for (size_t i = 0; i < len; ++i) {
            if (normalizeAlpha) {
                span->r = std::min(span->r, span->a);
                span->g = std::min(span->g, span->a);
                span->b = std::min(span->b, span->a);
            }
            if (m_hasColorTransform) {""")
    text = text[:start] + section + text[end:]
    return replace_once(text, "    /// Called by AGG to generate a scanline span for non-solid fills",
        """    bool isBitmap(unsigned style) const
    {
        return style < _styles.size() && _styles[style].isBitmap();
    }

    bool blendDirectBitmap(agg::renderer_base<agg::pixfmt_bgra32_pre>& ren,
                           int x, int y, unsigned len, const std::uint8_t* covers, unsigned style,
                           h1::TiledRgbRectangleColumns* rectangle = nullptr)
    {
        const auto mode = gnash_direct_bitmap_mode;
        if (!mode || !ren.inbox(x, y) || !ren.inbox(x + int(len) - 1, y)) return false;
        if (!_styles[style].blendDirect(ren.ren().pix_ptr(x, y), covers, x, y, len, rectangle)) return false;
        if (mode == 2) {
            ++gnash_direct_bitmap_profile[0];
            gnash_direct_bitmap_profile[1] += len;
        }
        return true;
    }

    /// Called by AGG to generate a scanline span for non-solid fills""")


def enable_fast_strokes(text):
    text = """#include "fast_stroke.h"
extern "C" {
extern bool gnash_fast_strokes;
extern int gnash_fast_curve_limit;
extern volatile std::uint32_t gnash_fast_stroke_projection_lookup;
volatile std::uint32_t gnash_native_detail_profile[3] = {};
volatile std::uint32_t gnash_fast_stroke_profile[3] = {};
volatile std::uint32_t gnash_long_fast_stroke_profile[3] = {};
}
""" + text
    text = replace_once(text, "    h1::StrokeCache _strokeCache;",
        "    h1::StrokeCache _strokeCache;\n    h1::FastStroke _fastStroke;")
    start = text.index("  void draw_outlines_impl(")
    end = text.index("  } // draw_outlines_impl", start)
    section = text[start:end]
    section = replace_once(section, """        _strokeCurve.attach(this_path_agg);
        auto& stroke = _strokeGenerator;

        const LineStyle&""", "        const LineStyle&")
    a = section.index("        // A repeated width")
    b = section.index("        rgba color =", a)
    exact = section[a:b]
    setup_end = exact.index("        ras.reset();")
    exact = exact[:setup_end] + """        const auto outcome = _strokeCache.add(ras, this_path_agg, stroke);
        ++h1::gnash_raster_profile[h1::stroke_cache_hits + static_cast<unsigned>(outcome)];
"""
    fast = """        ras.reset();
        {
          h1::RasterTimer timer(h1::stroke_edges);
          using FastOutcome = h1::FastStroke::Outcome;
          auto outcome = FastOutcome::fallback;
          if (gnash_fast_strokes) {
            // Keep the exact renderer for thick, hinted, or sharp-miter strokes.
            if (width >= 0.75 && width <= 3.0 && !lstyle.doPixelHinting() &&
                    lstyle.joinStyle() != JOIN_MITER && _alphaMasks.empty()) {
              outcome = _fastStroke.add(ras, this_path_gnash, static_cast<int>(width * 8.0 + 0.5),
                                       gnash_fast_stroke_projection_lookup != 0);
            }
            const auto result = static_cast<unsigned>(outcome);
            ++gnash_fast_stroke_profile[result];
            if (this_path_gnash.m_edges.size() > h1::FastStroke::shortEdgeLimit) {
              ++gnash_long_fast_stroke_profile[result];
            }
          }
          if (outcome == FastOutcome::fallback) {
            _strokeCurve.attach(this_path_agg);
            auto& stroke = _strokeGenerator;
"""
    section = section[:a] + fast + "\n".join(
        "    " + line.rstrip() if line.strip() else "" for line in exact.splitlines()
    ) + "\n          }\n        }\n\n" + section[b:]
    return text[:start] + section + text[end:]


def defer_rounded_strokes(text):
    text = replace_once(text, """        if (have_outline) {
            buildPaths_rounded(agg_paths_rounded, paths, line_styles,""",
        """        if (have_outline && !gnash_fast_strokes) {
            buildPaths_rounded(agg_paths_rounded, paths, line_styles,""")
    start = text.index("  void buildPaths_rounded(")
    end = text.index("  } //buildPaths_rounded", start) + len("  } //buildPaths_rounded")
    body = text[start:end]
    positions = body[body.index("      float prev_ax"):body.index("      if (closed)\n        new_path.close_polygon();")]
    rounded_path = """  static void buildRoundedStroke(agg::path_storage& new_path, const Path& this_path,
                                  const LineStyle& style)
  {
      const float subpixel_offset = 0.5f;
      const bool hinting = style.doPixelHinting();
      const bool closed = this_path.isClosed() && !style.noClose();
      const bool hairline = style.getThickness() <= 20;

""" + positions + """      if (closed) new_path.close_polygon();
  }

  void buildPaths_rounded(AggPaths& dest, const GnashPaths& paths,
                          const std::vector<LineStyle>& line_styles,
                          const std::vector<size_t>* indices)
  {
      h1::RasterTimer timer(h1::prepare_paths);
      dest.resize(paths.size());
      const size_t count = indices ? indices->size() : paths.size();
      for (size_t i = 0; i < count; ++i) {
          const size_t pno = indices ? (*indices)[i] : i;
          const auto& path = paths[pno];
          if (path.m_line) buildRoundedStroke(dest[pno], path, line_styles[path.m_line - 1]);
      }
  }"""
    text = text[:start] + rounded_path + text[end:]
    start = text.index("  void draw_outlines_impl(")
    end = text.index("  } // draw_outlines_impl", start)
    section = text[start:end]
    section = replace_once(section, "    ras_type& ras = _strokeRaster;",
                           "    ras_type& ras = _strokeRaster;\n    agg::path_storage lazyPath;")
    section = replace_once(section, """        agg::path_storage &this_path_agg = 
          const_cast<agg::path_storage&>(agg_paths[pno]);
        
""", "")
    section = replace_once(section, """            _strokeCurve.attach(this_path_agg);
            auto& stroke = _strokeGenerator;""", """            if (agg_paths.empty()) {
                h1::RasterTimer prepare(h1::prepare_paths);
                lazyPath.remove_all();
                buildRoundedStroke(lazyPath, this_path_gnash, lstyle);
            }
            auto& this_path_agg = agg_paths.empty() ? lazyPath : const_cast<agg::path_storage&>(agg_paths[pno]);
            _strokeCurve.attach(this_path_agg);
            auto& stroke = _strokeGenerator;""")
    return text[:start] + section + text[end:]


def fast_fill_curves(text):
    text = '#include "fill_curve_cache.h"\n' + text
    text = replace_once(text, "    h1::FillCoverageCache _fillCoverage;",
        "    h1::FillCoverageCache _fillCoverage;\n    h1::FillCurveCache _fillCurves;")
    text = replace_once(text, "volatile std::uint32_t gnash_fast_stroke_profile[3] = {};",
        """volatile std::uint32_t gnash_fast_stroke_profile[3] = {};
volatile std::uint32_t gnash_fast_fill_profile[2] = {};""")
    text = replace_once(text, "// --- ALPHA MASK BUFFER CONTAINER", """// Feed curves directly in AGG subpixels. Use symmetric subdivision so a
// boundary shared by two paths generates the same vertices in either direction.
struct FillPoint {
    int x, y;
};

inline FillPoint fillMidpoint(FillPoint a, FillPoint b)
{
    return {(a.x + b.x) / 2, (a.y + b.y) / 2};
}

template<class Raster>
void addFillQuadratic(Raster& raster, FillPoint a, FillPoint c, FillPoint b, int limit)
{
    const int dx = 2 * c.x - a.x - b.x;
    const int dy = 2 * c.y - a.y - b.y;
    // At t=1/2 the curve differs from the chord by (2*c-a-b)/4.
    if (dx >= -limit && dx <= limit && dy >= -limit && dy <= limit) {
        raster.line_to(b.x, b.y);
        return;
    }
    const FillPoint left = fillMidpoint(a, c), right = fillMidpoint(c, b);
    const FillPoint middle = fillMidpoint(left, right);
    addFillQuadratic(raster, a, left, middle, limit);
    addFillQuadratic(raster, middle, right, b, limit);
}

template<class Raster>
bool feedFastFillCurve(Raster& raster, const Path& path, int curveLimit,
                       h1::FillCurveCache::Bounds* bounds)
{
    // Bound subdivision depth and all arithmetic. Decline before writing any
    // vertices so that the regular AGG path can take over.
    constexpr int limit = h1::FillCurveCache::coordinateLimit;
    auto inRange = [bounds](const auto& p) {
        if (p.x < -limit || p.x > limit || p.y < -limit || p.y > limit) return false;
        if (bounds) bounds->include(p.x, p.y);
        return true;
    };
    if (!inRange(path.ap)) return false;
    unsigned edgeCount = 0;
    for (const auto& edge : path.m_edges) {
        if ((++edgeCount & 63u) == 0) h1::serviceAudioDuringEdges();
        if (!inRange(edge.ap) || !inRange(edge.cp)) return false;
    }
    FillPoint from{fillSubpixel(path.ap.x), fillSubpixel(path.ap.y)};
    raster.move_to(from.x, from.y);
    for (const auto& edge : path.m_edges) {
        if ((++edgeCount & 63u) == 0) h1::serviceAudioDuringEdges();
        const FillPoint end{fillSubpixel(edge.ap.x), fillSubpixel(edge.ap.y)};
        if (edge.straight()) raster.line_to(end.x, end.y);
        else addFillQuadratic(raster, from, {fillSubpixel(edge.cp.x), fillSubpixel(edge.cp.y)}, end,
                              curveLimit);
        from = end;
    }
    return true;
}

// --- ALPHA MASK BUFFER CONTAINER""")
    text = replace_once(text, """        if (have_shape) {
            buildFilledCurves(agg_paths, paths, prepared);
        }""", """        const auto* fastCurves = gnash_fast_strokes && prepared && _alphaMasks.empty()
            ? &prepared->curvedFills : nullptr;
        if (have_shape && !fastCurves) {
            buildFilledCurves(agg_paths, paths, prepared);
        }""")
    text = replace_once(text, "identity, &projection, &projected.fillBounds, fillClips);",
        """identity, &projection, &projected.fillBounds, fillClips, fastCurves,
                           prepared && prepared->solidFills ? gnash_fast_curve_limit : 128,
                           prepared ? prepared->identity : 0);""")
    signature = "    const ClipSelection* fillClips = nullptr) {"
    if text.count(signature) != 2:
        raise ValueError("Unexpected Gnash fill entry point signatures")
    text = text.replace(signature, """    const ClipSelection* fillClips = nullptr,
    const std::vector<size_t>* fastCurves = nullptr, int curveLimit = 128,
    std::uint32_t curveIdentity = 0) {""")
    text = replace_once(text, "sl, indices, identity, projection, fillBounds, fillClips);",
        "sl, indices, identity, projection, fillBounds, fillClips, fastCurves, curveLimit, curveIdentity);")
    return replace_once(text, """        if (!agg_paths.empty() && agg_paths[pno].total_vertices()) {""",
        """        if (fastCurves && std::binary_search(fastCurves->begin(), fastCurves->end(), pno)) {
            auto feedCurve = [&](auto& target, h1::FillCurveCache::Bounds* bounds) {
                return feedFastFillCurve(target, this_path_gnash, curveLimit, bounds);
            };
            if (_fillCurves.draw(rasc, curveIdentity, pno, projection, curveLimit, feedCurve)) {
                ++gnash_fast_fill_profile[0];
                if (curveLimit > 128) ++gnash_native_detail_profile[0];
            } else {
                ++gnash_fast_fill_profile[1];
                agg::path_storage path;
                GnashToAggPath(0.05).write(path, this_path_gnash);
                agg::conv_curve<agg::path_storage> curve(path);
                rasc.add_path(curve);
            }
        } else if (!agg_paths.empty() && agg_paths[pno].total_vertices()) {""")


def draw_device_glyphs(text):
    text = '#include "device_glyph.h"\n' + text
    draw = "  void drawGlyph(const SWF::ShapeRecord& shape, const rgba& color,"
    text = replace_once(text, draw, """  bool drawOpaqueDeviceGlyph(const h1::DeviceGlyphBitmap& glyph, const rgba& color,
                             const SWFMatrix& source)
  {
    SWFMatrix projection = _pathStageMatrix;
    projection.concatenate(source);
    if (projection.b() || projection.c() || projection.a() <= 0 || projection.d() <= 0 ||
        projection.tx() < -(1 << 25) || projection.tx() > (1 << 25) ||
        projection.ty() < -(1 << 25) || projection.ty() > (1 << 25)) return false;

    constexpr int side = h1::DeviceGlyphBitmap::side;
    constexpr int unit = h1::DeviceGlyphBitmap::unit;
    constexpr int baseline = h1::DeviceGlyphBitmap::baseline;
    // Keep coverage information on very small text.
    if (projection.d() < 12 * 20 * 65536 / (side * unit)) return false;
    std::array<int, side + 1> x, y;
    for (int i = 0; i <= side; ++i) {
        int32_t twipX = i * unit, twipY = (i - baseline) * unit;
        projection.transform(twipX, twipY);
        x[i] = h1::glyphPixelBoundary(twipX);
        y[i] = h1::glyphPixelBoundary(twipY);
    }

    const agg::rgba8 fill(color.m_r, color.m_g, color.m_b, 255);
    unsigned spans = 0;
    for (const auto* clip : _clipbounds_selected) {
        spans += h1::copyDeviceGlyph(glyph, x, y, clip->getMinX(), clip->getMinY(),
            clip->getMaxX() + 1, clip->getMaxY() + 1, [&](int left, int line, unsigned width) {
                m_pixf->copy_hline(left, line, width, fill);
            });
    }
    ++gnash_native_detail_profile[1];
    gnash_native_detail_profile[2] += spans;
    return true;
  }

""" + draw)
    return replace_once(text, """    GnashPaths paths;
    apply_matrix_to_path(shape.subshapes().front().paths(), paths, mat);""",
        """    const auto* deviceGlyph = shape.deviceGlyph();
    if (gnash_fast_strokes && deviceGlyph && color.m_a == 255 &&
        !m_drawing_mask && _alphaMasks.empty() && drawOpaqueDeviceGlyph(*deviceGlyph, color, mat)) {
        _clipbounds_selected.clear();
        return;
    }

    GnashPaths paths;
    apply_matrix_to_path(shape.subshapes().front().paths(), paths, mat);""")


def stream_renderer_paths(text):
    text = replace_once(text, "typedef std::vector<agg::path_storage> AggPaths;\n", "")
    text = replace_once(text, "EdgeToPath(AggPaths::value_type& path, double shift = 0)",
                        "EdgeToPath(agg::path_storage& path, double shift = 0)")
    start = text.index("/// Transposes Gnash paths to AGG paths")
    end = text.index("\n}", text.index("buildFilledCurves(", start)) + 2
    text = text[:start] + text[end:]

    text = replace_once(text, """    // convert gnash paths to agg paths.
    AggPaths agg_paths;    
    const auto* prepared = shape.preparedPaths(0);
    buildFilledCurves(agg_paths, paths, prepared);""",
        "    const auto* prepared = shape.preparedPaths(0);")
    text = replace_once(text, "    draw_shape(paths, agg_paths, sh, false, prepared ? &prepared->fills : nullptr);",
        """    draw_shape(paths, prepared ? &prepared->curvedFills : nullptr, sh, false,
               prepared ? &prepared->fills : nullptr);""")

    start = text.index("        AggPaths agg_paths;")
    end = text.index("        if (_clipbounds_selected.empty()) {", start)
    text = text[:start] + """        const auto* curvedFills = prepared ? &prepared->curvedFills : nullptr;
        const auto* fastCurves = gnash_fast_strokes && _alphaMasks.empty() ? curvedFills : nullptr;

""" + text[end:]
    text = replace_once(text, "draw_shape(paths, agg_paths, sh, true,", "draw_shape(paths, curvedFills, sh, true,")
    text = replace_once(text, "draw_outlines(paths, agg_paths_rounded, line_styles,", "draw_outlines(paths, line_styles,")
    text = replace_once(text, "        // Masks apparently do not use agg_paths, so return\n        // early\n", "")
    start = text.index("  void buildPaths_rounded(AggPaths& dest,")
    end = text.index("    // Initializes the internal styles class", start)
    text = text[:start] + text[end:]

    start = text.index('  /// Note the *coordinates* in "paths"')
    end = text.index("  void draw_shape(", start)
    text = text[:start] + text[end:]
    start = text.index("  void draw_shape(")
    end = text.index("  void draw_outlines(", start)
    fills = text[start:end]
    fills = fills.replace("const AggPaths& agg_paths,", "const std::vector<size_t>* curvedFills,")
    fills = fills.replace("(paths, agg_paths,", "(paths, curvedFills,")
    fills = replace_once(fills, "    auto& alloc = _fillSpans;", """    auto& alloc = _fillSpans;
    agg::path_storage curvePath;""")
    begin = fills.index("        // Straight edges already use integer screen twips.")
    finish = fills.index("            rasc.move_to(fillSubpixel(this_path_gnash.ap.x)", begin)
    fills = fills[:begin] + """        if (fastCurves && std::binary_search(fastCurves->begin(), fastCurves->end(), pno)) {
            auto feedCurve = [&](auto& target, h1::FillCurveCache::Bounds* bounds) {
                return feedFastFillCurve(target, this_path_gnash, curveLimit, bounds);
            };
            if (_fillCurves.draw(rasc, curveIdentity, pno, projection, curveLimit, feedCurve)) {
                ++gnash_fast_fill_profile[0];
                if (curveLimit > 128) ++gnash_native_detail_profile[0];
                continue;
            }
            ++gnash_fast_fill_profile[1];
        }

        const bool curved = curvedFills
            ? std::binary_search(curvedFills->begin(), curvedFills->end(), pno)
            : std::any_of(this_path_gnash.m_edges.begin(), this_path_gnash.m_edges.end(),
                          [](const Edge& edge) { return !edge.straight(); });
        if (curved) {
            {
                h1::RasterTimer prepare(h1::prepare_paths);
                curvePath.remove_all();
                GnashToAggPath(0.05).write(curvePath, this_path_gnash);
            }
            agg::conv_curve<agg::path_storage> curve(curvePath);
            rasc.add_path(curve);
        } else {
            // Feed straight edges at the same quantized screen coordinates.
""" + fills[finish:]
    text = text[:start] + fills + text[end:]

    start = text.index("  void draw_outlines(")
    outlines = text[start:]
    outlines = outlines.replace("    const AggPaths& agg_paths,\n", "")
    outlines = outlines.replace("(paths, agg_paths,", "(paths,")
    outlines = replace_once(outlines, """            if (agg_paths.empty()) {
                h1::RasterTimer prepare(h1::prepare_paths);
                lazyPath.remove_all();
                buildRoundedStroke(lazyPath, this_path_gnash, lstyle);
            }
            auto& this_path_agg = agg_paths.empty() ? lazyPath : const_cast<agg::path_storage&>(agg_paths[pno]);
            _strokeCurve.attach(this_path_agg);""", """            {
                h1::RasterTimer prepare(h1::prepare_paths);
                lazyPath.remove_all();
                buildRoundedStroke(lazyPath, this_path_gnash, lstyle);
            }
            _strokeCurve.attach(lazyPath);""")
    outlines = replace_once(outlines, "_strokeCache.add(ras, this_path_agg, stroke)",
                            "_strokeCache.add(ras, lazyPath, stroke)")
    text = text[:start] + outlines
    remaining = [line for line in text.splitlines() if "AggPaths" in line or "agg_paths" in line]
    assert not remaining, remaining
    return text


def accelerate_mask_spans(text):
    text = '#include "uniform_mask_span.h"\n' + text
    text = replace_once(text, "extern bool gnash_fast_strokes;",
        """extern bool gnash_fast_strokes;
extern bool gnash_mxu_masks;
extern bool gnash_aligned_mxu_masks_only;
extern bool gnash_uniform_mask_spans;
extern bool gnash_trace_uniform_mask_groups;
void flash_agg_mask_row_mxu(std::uint8_t*, const std::uint8_t*, unsigned);
void flash_agg_mask_row_unaligned_mxu(std::uint8_t*, const std::uint8_t*, unsigned);
volatile std::uint32_t gnash_mxu_mask_profile[4] = {};
volatile std::uint32_t gnash_unaligned_mask_profile[2] = {};
volatile std::uint32_t gnash_uniform_mask_profile[3] = {};""")
    text = text.replace("agg::alpha_mask_gray8", "H1AlphaMask")
    return replace_once(text, "class AlphaMask ",
        """class H1AlphaMask : public agg::alpha_mask_gray8
{
public:
    explicit H1AlphaMask(agg::rendering_buffer& buffer)
        : agg::alpha_mask_gray8(buffer), _buffer(buffer) {}

    void combine_hspan(int x, int y, agg::cover_type* dest, int length) const
    {
        if (!gnash_mxu_masks) {
            if (gnash_uniform_mask_spans && length >= 4 && x >= 0 &&
                    x <= static_cast<int>(_buffer.width()) - length &&
                    y >= 0 && y < static_cast<int>(_buffer.height())) {
                const auto* mask = _buffer.row_ptr(y) + x;
                if (gnash_trace_uniform_mask_groups) h1::combineUniformMaskSpan<true>(dest, mask, length);
                else h1::combineUniformMaskSpan<false>(dest, mask, length);
            } else {
                agg::alpha_mask_gray8::combine_hspan(x, y, dest, length);
            }
            return;
        }
        ++gnash_mxu_mask_profile[0];
        gnash_mxu_mask_profile[1] += length;

        constexpr int minChunk = 16;
        constexpr int maxChunk = 128;
        const int width = _buffer.width(), height = _buffer.height();
        if (length < minChunk || x < 0 || x > width - length || y < 0 || y >= height) {
            agg::alpha_mask_gray8::combine_hspan(x, y, dest, length);
            return;
        }
        const auto* mask = _buffer.row_ptr(y) + x;
        const auto destAddress = reinterpret_cast<std::uintptr_t>(dest);
        const auto maskAddress = reinterpret_cast<std::uintptr_t>(mask);
        const int prefix = -destAddress & 3u;
        const bool unalignedMask = (destAddress ^ maskAddress) & 3u;
        if (length - prefix < minChunk || (unalignedMask && gnash_aligned_mxu_masks_only)) {
            agg::alpha_mask_gray8::combine_hspan(x, y, dest, length);
            return;
        }
        int vectorLength = (length - prefix) & ~3;
        const int lastChunk = vectorLength % maxChunk;
        if (lastChunk < minChunk) vectorLength -= lastChunk;
        ++gnash_mxu_mask_profile[2];
        gnash_mxu_mask_profile[3] += vectorLength;
        if (unalignedMask) {
            ++gnash_unaligned_mask_profile[0];
            gnash_unaligned_mask_profile[1] += vectorLength;
        }
        const auto combine = unalignedMask ? flash_agg_mask_row_unaligned_mxu : flash_agg_mask_row_mxu;
        for (int i = 0; i < prefix; ++i) dest[i] = (dest[i] * mask[i] + 255) >> 8;
        int offset = prefix;
        const int end = prefix + vectorLength;
        while (offset < end) {
            const int chunk = std::min(maxChunk, end - offset);
            combine(dest + offset, mask + offset, chunk);
            offset += chunk;
        }
        for (; offset < length; ++offset) dest[offset] = (dest[offset] * mask[offset] + 255) >> 8;
    }

private:
    const agg::rendering_buffer& _buffer;
};

class AlphaMask """)


def defer_fill_inversions(text):
    text = replace_once(text, """        _stageMatrix(stage.invert()),
        _fillMatrix(fill.invert()),""",
        """        _stageMatrix(stage),
        _fillMatrix(fill),""")
    for style in ("GradientFill", "BitmapFill"):
        prefix = f"    void operator()(const {style}& f) const {{\n"
        text = replace_once(text, prefix, prefix + "        invertMatrices();\n")
    return replace_once(text, """    /// The inverted stage matrix.
    const SWFMatrix _stageMatrix;
    
    /// The inverted fill matrix.
    const SWFMatrix _fillMatrix;""",
        """    void invertMatrices() const
    {
        if (_inverted) return;
        _stageMatrix.invert();
        _fillMatrix.invert();
        _inverted = true;
    }

    mutable SWFMatrix _stageMatrix;
    mutable SWFMatrix _fillMatrix;
    mutable bool _inverted = false;""")


def use_sidecar_saves(text):
    text = '#include "gnash_sidecar.h"\n' + text
    start = text.index("    if (!rcfile.getSOLReadOnly()) {", text.index("SharedObject_as::flush(int"))
    end = text.index("    if (rcfile.getSOLReadOnly())", start)
    text = text[:start] + text[end:]
    start = text.index("    std::ofstream ofs(filespec.c_str(),", start)
    end = text.index("\n}\n", start)
    text = text[:start] + """    return h1::writeSidecarObject(filespec, header.data(), header.size(), buf.data(), buf.size());""" + text[end:]
    start = text.index("    std::string newspec = _solSafeDir;")
    end = text.index("    sh->setFilespec(newspec);", start)
    text = text[:start] + """    const bool rootPath = requestedPath.empty() || requestedPath == _basePath;
    const std::string newspec = rootPath ? "gnash/root/" + objName :
        "gnash/path/" + requestedPath + "/" + objName;
""" + text[end:]
    start = text.index("    struct stat st;", text.index("\nreadSOL(VM&"))
    end = text.index("        amf::Reader rd(buf, end, gl);", start)
    text = text[:start] + """    std::vector<std::uint8_t> sbuf;
    if (!h1::readSidecarObject(filespec, sbuf)) return data;
    if (sbuf.size() < 22 || sbuf[0] != 0 || sbuf[1] != 0xbf ||
            std::memcmp(sbuf.data() + 6, "TCSO", 4) != 0) return data;
    const std::size_t nameSize = (std::size_t(sbuf[16]) << 8) | sbuf[17];
    if (nameSize > sbuf.size() - 22) return data;
    const auto* buf = sbuf.data() + 22 + nameSize;
    const auto* end = sbuf.data() + sbuf.size();

    try {
""" + text[end:]
    text = replace_once(text, """byte %s", buf - sbuf.get());""", """byte %s", buf - sbuf.data());""")
    text = replace_once(text, """                ntohs(*(reinterpret_cast<const std::uint16_t*>(buf)));""",
                        """                (std::uint16_t(buf[0]) << 8) | buf[1];""")
    start = text.index("\nsharedobject_clear(const fn_call& fn)")
    end = text.index("\n}\n", start)
    return text[:start] + """
sharedobject_clear(const fn_call& fn)
{
    auto* obj = ensure<ThisIsNative<SharedObject_as>>(fn);
    if (obj->data() && h1::clearSidecarObject(obj->getFilespec()))
        obj->data()->clearProperties();
    return as_value();""" + text[end:]


def cache_case_keys(name, text):
    if name.name == "string_table.h":
        text = replace_once(text, "    std::map<key, key> _caseTable;",
            """    std::map<key, key> _caseTable;
    void setCaseKey(key source, key lower);

    struct CaseKey {
        key source = 0;
        key lower = 0;
    };
    static constexpr unsigned caseKeyCount = 128;
    mutable CaseKey _caseKeys[caseKeyCount] = {};""")
        return replace_once(text, "\ttable _table;", """    key findUncached(const std::string& name, bool insertUnfound);

    // Interned IDs stay valid for the lifetime of this table. Keep only
    // successful short lookups and compare the entire name on a hit.
    static constexpr unsigned shortKeyBytes = 24;
    static constexpr unsigned shortKeyCount = 128;
    struct ShortKey {
        key id = 0;
        unsigned char length = 0;
        char name[shortKeyBytes];
    };
    ShortKey _shortKeys[shortKeyCount] = {};

\ttable _table;""")
    text = replace_once(text, '#include "string_table.h"',
        '''#include "string_table.h"
#include <cstdint>
#include <cstring>

extern "C" {
extern bool gnash_case_key_cache;
// 0 is the same-build control. 2 also counts eligible lookups.
volatile std::uint32_t gnash_short_key_mode = 1;
volatile std::uint32_t gnash_short_key_profile[2] = {};
}''')
    text = replace_once(text, """string_table::find(const std::string& t_f, bool insert_unfound)
{
    if (t_f.empty()) return 0;""", """string_table::find(const std::string& name, bool insertUnfound)
{
    const auto length = name.size();
    if (!length) return 0;
    const auto mode = gnash_short_key_mode;
    if (!mode || length > shortKeyBytes) return findUncached(name, insertUnfound);

    const auto* bytes = reinterpret_cast<const unsigned char*>(name.data());
    const auto hash = length * 37u + bytes[0] * 17u +
        bytes[length / 2] * 13u + bytes[length - 1] * 7u;
    auto& cached = _shortKeys[hash % shortKeyCount];
    if (cached.id && cached.length == length && !std::memcmp(cached.name, name.data(), length)) {
        if (mode == 2) ++gnash_short_key_profile[0];
        return cached.id;
    }

    if (mode == 2) ++gnash_short_key_profile[1];
    const auto id = findUncached(name, insertUnfound);
    if (id) {
        std::memcpy(cached.name, name.data(), length);
        cached.length = static_cast<unsigned char>(length);
        cached.id = id;
    }
    return id;
}

string_table::key
string_table::findUncached(const std::string& t_f, bool insert_unfound)
{""")
    text = replace_once(text, "_caseTable[s.id] = already_locked_insert(t);",
        "setCaseKey(s.id, already_locked_insert(t));")
    text = replace_once(text, "_caseTable[ret] = nocase;", "setCaseKey(ret, nocase);")
    text = replace_once(text, "void\nstring_table::setHighestKnownLowercase(key k)",
        """void
string_table::setCaseKey(key source, key lower)
{
    _caseTable[source] = lower;
    auto& entry = _caseKeys[source % caseKeyCount];
    if (entry.source == source) entry.lower = lower;
}

void
string_table::setHighestKnownLowercase(key k)""")
    return replace_once(text, """    std::map<key, key>::const_iterator i = _caseTable.find(a);
    if ( i != _caseTable.end() ) return i->second;

    return a;""",
        """    auto& entry = _caseKeys[a % caseKeyCount];
    if (gnash_case_key_cache && entry.source == a) return entry.lower;
    const auto i = _caseTable.find(a);
    const auto lower = i == _caseTable.end() ? a : i->second;
    if (gnash_case_key_cache) entry = {a, lower};
    return lower;""")


def optimize_constant_gradient_rows(text):
    text = '#include "gradient_row.h"\n' + text
    text = replace_once(text, "#include <vector>", """#include <vector>
#include <algorithm>
#include <cstdint>
#include <type_traits>

extern "C" {
extern bool gnash_constant_gradient_rows;
extern bool gnash_integer_gradient_rows;
extern volatile std::uint32_t gnash_gradient_row_profile[3];
extern volatile std::uint32_t gnash_integer_gradient_profile[2];
}""")
    text = replace_once(text, "    // for non-solid styles:", """    virtual bool gradientRow(int, agg::rgba8&) { return false; }

    // for non-solid styles:""")
    text = replace_once(text, "        m_need_premultiply(false)", """        m_need_premultiply(false),
        m_constantRow(std::is_same<GradientType, agg::gradient_x>::value && mat.a() == 0),
        m_rowSlope(mat.c()), m_rowOffset(mat.tx())""")
    text = replace_once(text, """    void generate_span(Color* span, int x, int y, unsigned len) {
        m_sg.generate(span, x, y, len);""",
        """    bool gradientRow(int y, agg::rgba8& color) override
    {
        if (!gnash_constant_gradient_rows || !m_constantRow) return false;
        // A linear gradient evaluates transformed X only. With sx == 0,
        // both endpoints of every horizontal span have the same X coordinate.
        if (!m_rowValid || m_lastRow != y) {
            int subpixelX;
            if (gnash_integer_gradient_rows &&
                    gnash::h1::verticalGradientSubpixel(y, m_rowSlope, m_rowOffset, subpixelX)) {
                m_rowColor = m_sg.color_at_subpixel(subpixelX, 0);
                ++gnash_integer_gradient_profile[0];
            } else {
                m_sg.generate(&m_rowColor, 0, y, 1);
                ++gnash_integer_gradient_profile[1];
            }
            if (m_need_premultiply) m_rowColor.premultiply();
            m_lastRow = y;
            m_rowValid = true;
        }
        color = m_rowColor;
        return true;
    }

    void generate_span(Color* span, int x, int y, unsigned len) {
        Color flat;
        if (gradientRow(y, flat)) {
            ++gnash_gradient_row_profile[1];
            gnash_gradient_row_profile[2] += len;
            std::fill_n(span, len, flat);
            return;
        }
        m_sg.generate(span, x, y, len);""")
    text = replace_once(text, "    bool m_need_premultiply;", """    bool m_need_premultiply;
    const bool m_constantRow;
    const int m_rowSlope, m_rowOffset;
    bool m_rowValid = false;
    int m_lastRow = 0;
    Color m_rowColor;
""")
    text = replace_once(text, "    /// Called by AGG to generate a scanline span for non-solid fills", """    bool opaque_gradient_row(unsigned style, int y, agg::rgba8& color)
    {
        if (!_styles[style].gradientRow(y, color) || color.a != 255) return false;
        ++gnash_gradient_row_profile[0];
        return true;
    }

    /// Called by AGG to generate a scanline span for non-solid fills""")
    return replace_once(text, "  void generate_span(agg::gray8* /*span*/, int /*x*/, int /*y*/,",
        """  bool opaque_gradient_row(unsigned, int, agg::gray8&) const { return false; }

  void generate_span(agg::gray8* /*span*/, int /*x*/, int /*y*/,""")


def reuse_gradient_luts(text):
    text = '#include "gradient_lut_cache.h"\n#include <tuple>\n' + text
    text = replace_once(text, "/// AGG gradient fill style.", """// Each interpolation builds a different table from the same stop list.
using GradientTables = std::tuple<
    h1::GradientLutCache<InterpolatorRGB::Type<agg::rgba8>::type>,
    h1::GradientLutCache<InterpolatorLinearRGB::Type<agg::rgba8>::type>>;

/// AGG gradient fill style.""")
    begin = text.index("class GradientStyle : public AggStyle")
    end = text.index("/// A set of typedefs for a Gradient", begin)
    style = text[begin:end]
    style = replace_once(style, "SWFCxForm cx, int norm_size, GradientType gr = GradientType())",
        "const SWFCxForm& cx, int norm_size, GradientTables& tables, GradientType gr = GradientType())")
    style = replace_once(style, "        m_cx(std::move(cx)),\n", "")
    style = replace_once(style, "        m_sg(m_span_interpolator, m_gradient_adaptor, m_gradient_lut, 0,",
        """        m_gradient_lut(std::get<h1::GradientLutCache<ColorInterpolator>>(tables).resolve(fs, cx)),
        m_sg(m_span_interpolator, m_gradient_adaptor, *m_gradient_lut.lut, 0,""")
    style = replace_once(style, "        m_need_premultiply(false),\n", "")
    start = style.index("    {\n        // Build gradient lookup table")
    stop = style.index("    } // GradientStyle constructor", start)
    style = style[:start] + "    {\n" + style[stop:]
    style = replace_once(style, "    // Color transform\n    SWFCxForm m_cx;\n    \n", "")
    style = replace_once(style, "    ColorInterpolator m_gradient_lut;",
        "    typename h1::GradientLutCache<ColorInterpolator>::Table m_gradient_lut;")
    style = replace_once(style, "    bool m_need_premultiply;\n", "")
    style = style.replace("m_need_premultiply", "m_gradient_lut.premultiply")
    text = text[:begin] + style + text[end:]
    text = replace_once(text, "    StyleHandler() : \n        m_transparent(0, 0, 0, 0)",
        """    explicit StyleHandler(GradientTables& tables) :
        m_gradientTables(tables), m_transparent(0, 0, 0, 0)""")
    text = replace_once(text, "    agg::rgba8 m_transparent;", "    GradientTables& m_gradientTables;\n    agg::rgba8 m_transparent;")
    for args, updated in (
        ("fs, mat, cx, 256", "fs, mat, cx, 256, m_gradientTables"),
        ("fs, mat, cx, 32.0, gr", "fs, mat, cx, 32.0, m_gradientTables, gr"),
        ("fs, mat, cx, 64 / 2", "fs, mat, cx, 64 / 2, m_gradientTables"),
    ):
        text = replace_once(text, "new typename T::Type(" + args + ")", "new typename T::Type(" + updated + ")")
    return text


def cache_large_fill_coverage(text):
    text = '#include <cstdint>\nextern "C" volatile std::uint32_t gnash_large_fill_coverage_mode;\n' + text
    text = replace_once(text, """                const auto identity = prepared && prepared->edgeCount <= 128 ? prepared->identity : 0;
                draw_shape(paths, curvedFills, sh, true, prepared ? &prepared->fills : nullptr,
                           identity, &projection, &projected.fillBounds, fillClips, fastCurves,
                           prepared && prepared->solidFills ? gnash_fast_curve_limit : 128,
                           prepared ? prepared->identity : 0);""", """                const auto largeCoverage = prepared && prepared->edgeCount > 128 &&
                    prepared->edgeCount <= 768 && prepared->fills.size() <= 32 && _alphaMasks.empty() &&
                    std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value
                    ? gnash_large_fill_coverage_mode : 0u;
                const auto identity = prepared && (prepared->edgeCount <= 128 || largeCoverage)
                    ? prepared->identity : 0;
                draw_shape(paths, curvedFills, sh, true, prepared ? &prepared->fills : nullptr,
                           identity, &projection, &projected.fillBounds, fillClips, fastCurves,
                           prepared && prepared->solidFills ? gnash_fast_curve_limit : 128,
                           prepared ? prepared->identity : 0, largeCoverage);""")
    assert text.count("    std::uint32_t curveIdentity = 0) {") == 2
    text = text.replace("    std::uint32_t curveIdentity = 0) {",
                        "    std::uint32_t curveIdentity = 0, unsigned largeCoverage = 0) {")
    text = replace_once(text, "sl, indices, identity, projection, fillBounds, fillClips, fastCurves, curveLimit, curveIdentity);",
        "sl, indices, identity, projection, fillBounds, fillClips, fastCurves, curveLimit, curveIdentity, largeCoverage);")
    text = replace_once(text, "unclipped ? 0 : bounds->getMaxX(), unclipped ? 0 : bounds->getMaxY(), even_odd}};",
        """unclipped ? 0 : bounds->getMaxX(), unclipped ? 0 : bounds->getMaxY(), even_odd}};
        if (largeCoverage && fastCurves) key.back() |= (curveLimit << 2) | 2;""")
    return replace_once(text, "_fillCoverage.draw(key, rasc, feed, blend);",
        "_fillCoverage.draw(key, rasc, feed, blend, largeCoverage);")


def simplify_large_grayscale_tiling(name, text):
    if name.name == "Renderer_agg_style.h":
        text = replace_once(text, '#include "gradient_lut_cache.h"', '''#include "gradient_lut_cache.h"
#include "low_contrast_texture.h"
extern "C" volatile std::uint32_t gnash_flat_tile_count;
''')
        begin = text.index("struct AddStyles :")
        end = text.index("\n};", begin)
        style = text[begin:end]
        style = replace_once(style, "StyleHandler& sh, Quality q)",
            "StyleHandler& sh, Quality q, unsigned flatTileMode = 0)")
        style = replace_once(style, "        _quality(q)", "        _quality(q),\n        _flatTileMode(flatTileMode)")
        style = replace_once(style, "    const Quality _quality;", "    const Quality _quality;\n    const unsigned _flatTileMode;")
        style = replace_once(style, "        const CachedBitmap* bm = f.bitmap(); ", "")
        style = replace_once(style, """    void operator()(const BitmapFill& f) const {
        invertMatrices();""", """    void operator()(const BitmapFill& f) const {
        const CachedBitmap* bm = f.bitmap();
        if (_flatTileMode && f.type() == BitmapFill::TILED && bm && !bm->disposed()) {
            const auto* bitmap = dynamic_cast<const agg_bitmap_info*>(bm);
            std::uint8_t gray;
            if (bitmap && bitmap->get_bpp() == 24 && h1::meanGrayTexture(bitmap->get_data(),
                    bitmap->get_width(), bitmap->get_height(), bitmap->get_rowlen(), gray)) {
                const auto color = _cx.transform(rgba(gray, gray, gray, 255));
                _sh.add_color(agg::rgba8_pre(color.m_r, color.m_g, color.m_b, color.m_a));
                if (_flatTileMode == 2) ++gnash_flat_tile_count;
                return;
            }
        }
        invertMatrices();""")
        return text[:begin] + style + text[end:]

    text = '#include <cstdint>\nextern "C" volatile std::uint32_t gnash_flat_tile_mode;\n' + text
    text = replace_once(text, """        {
            h1::RasterTimer timer(h1::shape_bounds);
            SWFRect bounds;""", """        SWFRect bounds;
        {
            h1::RasterTimer timer(h1::shape_bounds);""")
    text = replace_once(text, """        select_clipbounds(shape.getBounds(), xform.matrix);

        const auto& subshapes""", """        select_clipbounds(shape.getBounds(), xform.matrix);
        unsigned flatTileMode = 0;
        if (std::is_same<PixelFormat, agg::pixfmt_bgra32_pre>::value &&
                !m_drawing_mask && _alphaMasks.empty() && !_clipbounds_selected.empty()) {
            const auto mode = gnash_flat_tile_mode;
            if (mode) {
                const auto screen = world_to_pixel(bounds);
                if (screen.isFinite() &&
                        std::int64_t(screen.getMaxX()) - screen.getMinX() >= 160 &&
                        std::int64_t(screen.getMaxY()) - screen.getMinY() >= 72) flatTileMode = mode;
            }
        }

        const auto& subshapes""")
    text = replace_once(text, "xform.colorTransform, shape.preparedPaths(s));",
        "xform.colorTransform, shape.preparedPaths(s), flatTileMode);")
    text = replace_once(text, "        const SWFCxForm& cx, const SWF::PreparedShapePaths* prepared)",
        "        const SWFCxForm& cx, const SWF::PreparedShapePaths* prepared, unsigned flatTileMode)")
    text = replace_once(text, "build_agg_styles(sh, FillStyles, mat, cx);",
        "build_agg_styles(sh, FillStyles, mat, cx, flatTileMode);")
    text = replace_once(text, "        const SWFMatrix& fillstyle_matrix, const SWFCxForm& cx) {",
        "        const SWFMatrix& fillstyle_matrix, const SWFCxForm& cx, unsigned flatTileMode = 0) {")
    return replace_once(text, "const AddStyles st(stage_matrix, fillstyle_matrix, cx, sh, _quality);",
        "const AddStyles st(stage_matrix, fillstyle_matrix, cx, sh, _quality, flatTileMode);")


def bound_long_mp3_pcm(name, text):
    if name.as_posix() == "libsound/LiveSound.h":
        text = replace_once(text, "            size_t inPoint);", "            size_t inPoint, bool streamDecodedData = false);")
        text = replace_once(text, "assert(pos < _decodedData.size());",
                            "assert(pos >= _decodedOffset && pos - _decodedOffset < _decodedData.size());")
        text = replace_once(text, "_decodedData.data() + pos);", "_decodedData.data() + (pos - _decodedOffset));")
        text = replace_once(text, """    void appendDecodedData(std::uint8_t* data, unsigned int size) {
        _decodedData.append(data, size);
        delete [] data;
    }""", """    void appendDecodedData(std::uint8_t* data, unsigned int size);

    bool streamsDecodedData() const { return _streamDecodedData; }

    void rewindDecodedData(media::MediaHandler& mh, const media::SoundInfo& info) {
        _decodedData.resize(0);
        _decodedOffset = 0;
        _decoder.reset();
        createDecoder(mh, info);
    }""")
        text = replace_once(text, "const unsigned int dds = _decodedData.size();",
                            "const size_t dds = _decodedOffset + _decodedData.size();")
        return replace_once(text, "    SimpleBuffer _decodedData;", """    SimpleBuffer _decodedData;
    size_t _decodedOffset = 0;
    const bool _streamDecodedData;""")

    if name.as_posix() == "libsound/LiveSound.cpp":
        text = replace_once(text, '#include "LiveSound.h"', '''#include "LiveSound.h"
#include <new>

extern "C" {
volatile std::uint32_t gnash_long_mp3_pcm[3] = {};
// Failed append: incoming bytes, decoded bytes, capacity, and bounded-mode flag.
volatile std::uint32_t gnash_pcm_cache_failure[4] = {};
}''')
        text = replace_once(text, "        size_t inPoint)", "        size_t inPoint, bool streamDecodedData)")
        text = replace_once(text, "    _samplesFetched(0)", "    _samplesFetched(0),\n    _streamDecodedData(streamDecodedData)")
        return replace_once(text, "void\nLiveSound::createDecoder", """void
LiveSound::appendDecodedData(std::uint8_t* data, unsigned int size)
{
    std::unique_ptr<std::uint8_t[]> decoded(data);
    if (!size) return;
    if (_streamDecodedData) {
        // moreData() only asks for another block after this one has played.
        _decodedOffset += _decodedData.size();
        _decodedData.resize(0);
        ++gnash_long_mp3_pcm[0];
        if (size > gnash_long_mp3_pcm[1]) gnash_long_mp3_pcm[1] = size;
    }
    const auto previousSize = _decodedData.size();
    const auto previousCapacity = _decodedData.capacity();
    try {
        _decodedData.append(decoded.get(), size);
    }
    catch (const std::bad_alloc&) {
        gnash_pcm_cache_failure[0] = size;
        gnash_pcm_cache_failure[1] = previousSize;
        gnash_pcm_cache_failure[2] = previousCapacity;
        gnash_pcm_cache_failure[3] = _streamDecodedData;
        throw;
    }
}

void
LiveSound::createDecoder""")

    if name.as_posix() == "libsound/EmbedSoundInst.h":
        return replace_once(text, "    EmbedSound& _soundDef;",
                            "    EmbedSound& _soundDef;\n    media::MediaHandler& _mediaHandler;")

    text = replace_once(text, "namespace gnash {\nnamespace sound {", """extern "C" {
extern bool gnash_bound_long_mp3_pcm;
extern bool gnash_progressive_loading;
extern volatile std::uint32_t gnash_long_mp3_pcm[3];
volatile std::uint32_t gnash_progressive_short_mp3 = 0;
}

namespace gnash {
namespace sound {

namespace {

bool streamEmbeddedMp3(const media::SoundInfo& info)
{
    const auto rate = info.getSampleRate();
    if (!gnash_bound_long_mp3_pcm || info.getFormat() != media::AUDIO_CODEC_MP3 || !rate) return false;
    if (info.getSampleCount() / rate >= 3) return true;
    // Large movies can exhaust contiguous memory even with short event sounds.
    if (gnash_progressive_loading) ++gnash_progressive_short_mp3;
    return gnash_progressive_loading;
}

} // anonymous namespace""")
    text = replace_once(text, "LiveSound(mediaHandler, soundData.soundinfo, inPoint),",
                        "LiveSound(mediaHandler, soundData.soundinfo, inPoint, streamEmbeddedMp3(soundData.soundinfo)),")
    text = replace_once(text, "        _soundDef(soundData)", "        _soundDef(soundData),\n        _mediaHandler(mediaHandler)")
    return replace_once(text, """            if (loopCount > 0) --loopCount;
            restart();""", """            if (loopCount > 0) --loopCount;
            if (streamsDecodedData()) {
                // Restart the codec as well as the playback position and envelope.
                decodingPosition = 0;
                current_env = 0;
                rewindDecodedData(_mediaHandler, _soundDef.soundinfo);
                ++gnash_long_mp3_pcm[2];
            }
            restart();""")


def defer_shapes(name, text):
    if name.name == "SWFMovieDefinition.h":
        text = replace_once(text, "    DSOTEXPORT ~SWFMovieDefinition();", """    DSOTEXPORT ~SWFMovieDefinition();

    std::weak_ptr<movie_definition*> deferredShapeSource() {
        if (!_deferredShapeSource) _deferredShapeSource = std::make_shared<movie_definition*>(this);
        return _deferredShapeSource;
    }""")
        return replace_once(text, "    const RunResources& _runResources;", """    std::shared_ptr<movie_definition*> _deferredShapeSource;
    const RunResources& _runResources;""")

    if name.name == "SWFMovieDefinition.cpp":
        return replace_once(text, "SWFMovieDefinition::~SWFMovieDefinition()\n{", """SWFMovieDefinition::~SWFMovieDefinition()
{
    if (_deferredShapeSource) *_deferredShapeSource = nullptr;""")

    if name.name == "Shape.h":
        text = replace_once(text, "            DisplayObject* parent)",
                            "            DisplayObject* parent, const SWF::DefinitionTag* source)")
        text = replace_once(text, "\t\t_def(def)", "\t\t_source(source),\n\t\t_def(def)")
        return replace_once(text, "    const boost::intrusive_ptr<const SWF::DefineShapeTag> _def;",
                            """    // The movie owns bitmap fills and may differ from the parent movie for imported shapes.
    const boost::intrusive_ptr<const SWF::DefinitionTag> _source;
    const boost::intrusive_ptr<const SWF::DefineShapeTag> _def;""")

    if name.name == "DefineShapeTag.h":
        text = replace_once(text, "\tclass RunResources;", "\tclass RunResources;\n    class SWFMovieDefinition;")
        text = replace_once(text, "    // Display a Shape character.", "    ~DefineShapeTag();\n\n    // Display a Shape character.")
        return replace_once(text, """    /// The actual shape data is stored in this record.
    const ShapeRecord _shape;""", """    DefineShapeTag(SWFStream& in, TagType tag, SWFMovieDefinition& m,
            const RunResources& r, std::uint16_t id, unsigned length);
    void materialize() const;

    struct Deferred;
    std::weak_ptr<movie_definition*> _source;
    mutable std::unique_ptr<Deferred> _deferred;
    mutable ShapeRecord _shape;""")

    text = replace_once(text, '#include "Transform.h"', '''#include "Transform.h"
#include "SWFMovieDefinition.h"
#include "TypesParser.h"
#include "GnashException.h"
#include "buffered_swf_stream.h"
#include "raster_profile.h"
#include "audio.h"

extern "C" {
// Definitions kept encoded, bytes read, definitions materialized, and longest materialization in TCU ticks.
volatile std::uint32_t gnash_deferred_shapes[4] = {};
}''')
    text = replace_once(text, "    DefineShapeTag* ch = new DefineShapeTag(in, tag, m, r, id);", """    const auto begin = in.tell();
    const auto end = in.get_tag_end_position();
    if (end >= begin && end - begin >= 512 && end - begin <= 512 * 1024) {
        if (auto* owner = dynamic_cast<SWFMovieDefinition*>(&m)) {
            m.addDisplayObject(id, new DefineShapeTag(in, tag, *owner, r, id, end - begin));
            return;
        }
    }
    DefineShapeTag* ch = new DefineShapeTag(in, tag, m, r, id);""")
    text = replace_once(text, "\treturn new Shape(getRoot(gl), nullptr, this, parent);", """    const auto source = _source.lock();
    return new Shape(getRoot(gl), nullptr, this, parent, source ? *source : nullptr);""")
    text = replace_once(text, "    return _shape.pointTest(x, y, wm);", "    materialize();\n    return _shape.pointTest(x, y, wm);")
    text = replace_once(text, "    renderer.drawShape(_shape, xform);", "    materialize();\n    renderer.drawShape(_shape, xform);")
    return replace_once(text, "void\nDefineShapeTag::loader", """struct DefineShapeTag::Deferred {
    Deferred(SWFStream& in, TagType tag, const RunResources& r, unsigned length)
        : bytes(readTag(in, tag, length)), resources(r) {}

    static std::vector<unsigned char> readTag(SWFStream& in, TagType tag, unsigned length) {
        std::vector<unsigned char> data(length + h1::bufferedTagHeaderSize);
        h1::writeBufferedTagHeader(data.data(), tag, length);
        if (in.read(reinterpret_cast<char*>(data.data() + h1::bufferedTagHeaderSize), length) != length) {
            throw ParserException("Truncated shape definition");
        }
        return data;
    }

    h1::BufferedSwfStream bytes;
    const RunResources& resources;
};

DefineShapeTag::~DefineShapeTag() = default;

DefineShapeTag::DefineShapeTag(SWFStream& in, TagType tag, SWFMovieDefinition& m,
        const RunResources& r, std::uint16_t id, unsigned length)
    : DefinitionTag(id), _source(m.deferredShapeSource()),
      _deferred(std::make_unique<Deferred>(in, tag, r, length))
{
    // Bounds are needed for clipping and bBox tests even before the first draw.
    SWFStream header(&_deferred->bytes);
    header.open_tag();
    _shape.setBounds(readRect(header));
    _deferred->bytes.seek(0);
    ++gnash_deferred_shapes[0];
    gnash_deferred_shapes[1] += length;
}

void DefineShapeTag::materialize() const
{
    if (!_deferred) return;
    auto pending = std::move(_deferred);
    const auto source = _source.lock();
    if (!source || !*source) return;

    const auto started = h1::rasterTicks();
    h1::serviceAudioDuringWork();
    try {
        SWFStream input(&pending->bytes);
        const auto tag = input.open_tag();
        _shape.readSwf(input, tag, **source, pending->resources);
        input.close_tag();
        ++gnash_deferred_shapes[2];
    }
    catch (const ParserException& error) {
        _shape.clear();
        log_error("Could not read deferred shape %d: %s", id(), error.what());
    }
    h1::serviceAudioDuringWork();
    const auto elapsed = h1::rasterTicks() - started;
    if (elapsed > gnash_deferred_shapes[3]) gnash_deferred_shapes[3] = elapsed;
}

void
DefineShapeTag::loader""")


def defer_font_glyphs(name, text):
    if name.name == "DefineFontTag.h":
        text = replace_once(text, '#include "Font.h"', '#include "Font.h"\n#include "IOChannel.h"')
        text = replace_once(text, "    /// Check for the existence of a Font::CodeTable.",
                            "    ShapeRecord* embeddedGlyph(std::size_t index) const;\n\n    /// Check for the existence of a Font::CodeTable.")
        return replace_once(text, "    Font::GlyphInfoRecords _glyphTable;", """    mutable Font::GlyphInfoRecords _glyphTable;

    struct EncodedGlyphs {
        std::vector<unsigned char> bytes;
        std::vector<std::unique_ptr<IOChannel>> checkpoints;
        std::vector<std::uint32_t> offsets;
        int swfVersion;
    };
    std::unique_ptr<EncodedGlyphs> _encodedGlyphs;""")

    if name.name == "Font.cpp":
        return replace_once(text, """    if (index >= 0 && (size_t)index < lookup.size()) {
        return lookup[index].glyph.get();
    }""", """    if (index >= 0 && (size_t)index < lookup.size()) {
        return (embedded && _fontTag) ? _fontTag->embeddedGlyph(index) : lookup[index].glyph.get();
    }""")

    text = replace_once(text, "namespace gnash {\nnamespace SWF {", """#include "buffered_swf_stream.h"
#include "zlib_adapter.h"
#include <functional>

extern "C" {
// Fonts kept encoded, glyph count, original outline bytes, and glyphs decoded on use.
volatile std::uint32_t gnash_deferred_glyphs[4] = {};
// Fonts backed by CWS, checkpoints, outline bytes, glyph reads, and longest seek.
volatile std::uint32_t gnash_checkpoint_glyphs[5] = {};
bool gnash_checkpoint_glyphs_enabled = true;
}

namespace gnash {
namespace SWF {

namespace {
constexpr unsigned glyphCheckpointStep = 128 * 1024;
}

ShapeRecord* DefineFontTag::embeddedGlyph(std::size_t index) const
{
    auto& glyph = _glyphTable[index].glyph;
    if (glyph || !_encodedGlyphs) return glyph.get();

    const auto start = _encodedGlyphs->offsets[index];
    const auto length = _encodedGlyphs->offsets[index + 1] - start;
    std::vector<unsigned char> data(length + h1::bufferedTagHeaderSize);
    h1::writeBufferedTagHeader(data.data(), DEFINEFONT2, length);
    auto* outline = data.data() + h1::bufferedTagHeaderSize;
    auto parsed = std::make_unique<ShapeRecord>();
    try {
        const auto& checkpoints = _encodedGlyphs->checkpoints;
        if (checkpoints.empty()) {
            std::copy_n(_encodedGlyphs->bytes.data() + start, length, outline);
        }
        else {
            const auto page = std::min<std::size_t>(start / glyphCheckpointStep, checkpoints.size() - 1);
            const auto skip = start - page * glyphCheckpointStep;
            const auto& source = *checkpoints[page];
            auto cursor = zlib_adapter::copyInflater(source);
            if (!cursor || !cursor->seek(source.tell() + static_cast<std::streamoff>(skip)) ||
                    cursor->read(outline, length) != static_cast<std::streamsize>(length)) {
                throw ParserException("Could not read a compressed SWF glyph");
            }
            ++gnash_checkpoint_glyphs[3];
            if (skip > gnash_checkpoint_glyphs[4]) gnash_checkpoint_glyphs[4] = skip;
        }
        h1::BufferedSwfStream bytes(std::move(data));
        SWFStream input(&bytes);
        input.open_tag();
        parsed->readEmbeddedGlyph(input, _encodedGlyphs->swfVersion);
        ++gnash_deferred_glyphs[3];
    }
    catch (const ParserException& error) {
        parsed->clear();
        log_error("Could not read deferred glyph %u: %s", static_cast<unsigned>(index), error.what());
    }
    glyph = std::move(parsed);
    return glyph.get();
}""")
    start = text.index("    // Read the glyph shapes.\n    for (size_t i = 0; i < glyph_count; ++i)")
    end = text.index("    const unsigned long current_position = in.tell();", start)
    original = text[start:end].rstrip("\n")
    return text[:start] + """    // Large DefineFont3 tables often contain thousands of outlines that are never displayed.
    const auto tagEnd = in.get_tag_end_position();
    if (_subpixelFont && glyph_count >= 256 && font_code_offset > 0 && tagEnd >= table_base &&
            static_cast<unsigned long>(font_code_offset) <= tagEnd - table_base &&
            offsets.front() >= in.tell() - table_base && offsets.back() < static_cast<unsigned>(font_code_offset) &&
            std::adjacent_find(offsets.begin(), offsets.end(), std::greater_equal<std::uint32_t>()) == offsets.end()) {
        const auto first = offsets.front();
        const auto length = static_cast<unsigned>(font_code_offset) - first;
        if (length <= 2u * 1024 * 1024) {
            auto encoded = std::make_unique<EncodedGlyphs>();
            const auto begin = table_base + first;
            if (!in.seek(begin)) throw ParserException("Truncated encoded font outlines");
            std::unique_ptr<IOChannel> checkpoint;
            if (gnash_checkpoint_glyphs_enabled && length >= 2 * glyphCheckpointStep) {
                checkpoint = zlib_adapter::copyInflater(in.alignedInput());
            }
            if (checkpoint) {
                for (unsigned offset = 0; checkpoint; offset += glyphCheckpointStep) {
                    encoded->checkpoints.push_back(std::move(checkpoint));
                    if (length - offset <= glyphCheckpointStep) break;
                    if (!in.seek(begin + offset + glyphCheckpointStep)) {
                        throw ParserException("Truncated encoded font outlines");
                    }
                    checkpoint = zlib_adapter::copyInflater(in.alignedInput());
                }
                if (!in.seek(begin + length)) throw ParserException("Truncated encoded font outlines");
                ++gnash_checkpoint_glyphs[0];
                gnash_checkpoint_glyphs[1] += encoded->checkpoints.size();
                gnash_checkpoint_glyphs[2] += length;
            }
            else {
                encoded->bytes.resize(length);
                if (in.read(reinterpret_cast<char*>(encoded->bytes.data()), length) != length) {
                    throw ParserException("Truncated encoded font outlines");
                }
            }
            offsets.push_back(font_code_offset);
            for (auto& offset : offsets) offset -= first;
            encoded->offsets = std::move(offsets);
            encoded->swfVersion = m.get_version();
            ++gnash_deferred_glyphs[0];
            gnash_deferred_glyphs[1] += glyph_count;
            gnash_deferred_glyphs[2] += length;
            _encodedGlyphs = std::move(encoded);
        }
    }
    if (!_encodedGlyphs) {
""" + "\n".join("    " + line if line else "" for line in original.splitlines()) + "\n    }\n\n" + text[end:]


def stream_large_mp3(name, text):
    if name.name == "SWFStream.h":
        return replace_once(text, "\tSWFStream(IOChannel* input);", """\tSWFStream(IOChannel* input);

    // Access the aligned input cursor for a seekable CWS asset checkpoint.
    IOChannel& alignedInput() { align(); return *m_input; }""")

    if name.name == "zlib_adapter.h":
        return replace_once(text, "        make_inflater(std::unique_ptr<IOChannel> in);", """        make_inflater(std::unique_ptr<IOChannel> in);

    // Duplicate a CWS inflate cursor, including its current dictionary and unread input.
    std::unique_ptr<IOChannel> copyInflater(const IOChannel& input);

    // A short-lived read can borrow the fixed inflate state and window on H1.
    std::unique_ptr<IOChannel> copyInflaterForReading(const IOChannel& input);

    // The first two active compressed sounds keep independent inflate cursors.
    std::unique_ptr<IOChannel> copyInflaterForSound(const IOChannel& input);""")

    if name.name == "zlib_adapter.cpp":
        text = replace_once(text, '#include <algorithm>', '#include <algorithm>\n#include <cstddef>')
        text = replace_once(text, "    z_stream m_zstream;", "    mutable z_stream m_zstream;")
        text = replace_once(text, "class InflaterIOChannel : public IOChannel",
                            "namespace { struct InflateReserve; }\n\nclass InflaterIOChannel : public IOChannel")
        text = replace_once(text, "    InflaterIOChannel(std::unique_ptr<IOChannel> in);", """    InflaterIOChannel(std::unique_ptr<IOChannel> in);
    InflaterIOChannel(const InflaterIOChannel& source, InflateReserve* reserve = nullptr);""")
        text = replace_once(text, "        rewind_unused_bytes();", "        if (m_in.unique() && !m_error) rewind_unused_bytes();")
        text = replace_once(text, "    std::unique_ptr<IOChannel> m_in;", """    // On H1 parsing and audio run cooperatively. Each cursor repositions this shared input on refill.
    std::shared_ptr<IOChannel> m_in;
    std::streampos m_rawPosition;""")
        text = replace_once(text, "        const int pos = m_in->tell();", "        const int pos = static_cast<int>(m_rawPosition);")
        text = replace_once(text, "    m_logical_stream_pos = m_initial_stream_pos;", """    m_rawPosition = m_initial_stream_pos;
    m_logical_stream_pos = m_initial_stream_pos;""")
        text = replace_once(text, "            const int new_bytes = m_in->read(m_rawdata, ZBUF_SIZE);", """            if (m_in->tell() != m_rawPosition && !m_in->seek(m_rawPosition)) {
                m_error = true;
                return 0;
            }
            const int new_bytes = m_in->read(m_rawdata, ZBUF_SIZE);
            if (new_bytes < 0) {
                m_error = true;
                return 0;
            }
            m_rawPosition += new_bytes;""")
        text = replace_once(text, "    m_initial_stream_pos(m_in->tell()),", """    m_rawPosition(m_in->tell()),
    m_initial_stream_pos(m_rawPosition),""")
        return replace_once(text, "std::unique_ptr<IOChannel> make_inflater(std::unique_ptr<IOChannel> in)", """namespace {

struct InflateReserve {
    alignas(std::max_align_t) unsigned char state[8 * 1024];
    alignas(std::max_align_t) unsigned char window[32 * 1024];
    bool stateUsed = false;
    bool windowUsed = false;

    bool available() const { return !stateUsed && !windowUsed; }
};

// The H1 loader and audio callbacks run cooperatively. Shared checkpoints
// own their heap copies, and active audio cannot block a short sprite read.
InflateReserve readInflateReserve;
InflateReserve soundInflateReserves[2];

voidpf allocateReservedInflate(voidpf context, uInt count, uInt size)
{
    auto& reserve = *static_cast<InflateReserve*>(context);
    const std::size_t bytes = std::size_t(count) * size;
    if (bytes == sizeof(reserve.window) && !reserve.windowUsed) {
        reserve.windowUsed = true;
        return reserve.window;
    }
    if (bytes <= sizeof(reserve.state) && !reserve.stateUsed) {
        reserve.stateUsed = true;
        return reserve.state;
    }
    return nullptr;
}

void freeReservedInflate(voidpf context, voidpf address)
{
    auto& reserve = *static_cast<InflateReserve*>(context);
    if (address == reserve.state) reserve.stateUsed = false;
    else if (address == reserve.window) reserve.windowUsed = false;
}

int copyReservedInflate(z_stream& destination, z_stream& source, InflateReserve& reserve)
{
    // inflateCopy allocates through the source stream and preserves those
    // callbacks in the destination. Keep the source's own allocator intact.
    const auto alloc = source.zalloc;
    const auto free = source.zfree;
    const auto opaque = source.opaque;
    source.zalloc = allocateReservedInflate;
    source.zfree = freeReservedInflate;
    source.opaque = &reserve;
    const auto result = inflateCopy(&destination, &source);
    source.zalloc = alloc;
    source.zfree = free;
    source.opaque = opaque;
    return result;
}

}

extern "C" {
// Clones using the fixed storage and temporary reads that fell back to the heap.
volatile std::uint32_t gnash_cws_read_reserve[2] = {};
volatile std::uint32_t gnash_cws_sound_reserve[2] = {};
}

InflaterIOChannel::InflaterIOChannel(const InflaterIOChannel& source, InflateReserve* reserve)
    : m_in(source.m_in), m_rawPosition(source.m_rawPosition),
      m_initial_stream_pos(source.m_initial_stream_pos), m_zstream(),
      m_logical_stream_pos(source.m_logical_stream_pos), m_at_eof(source.m_at_eof), m_error(true)
{
    if (source.m_error || m_rawPosition < std::streampos(0)) return;
    auto& stream = source.m_zstream;
    const auto result = reserve ? copyReservedInflate(m_zstream, stream, *reserve) : inflateCopy(&m_zstream, &stream);
    if (result != Z_OK) return;
    if (m_zstream.avail_in) std::copy_n(m_zstream.next_in, m_zstream.avail_in, m_rawdata);
    m_zstream.next_in = m_zstream.avail_in ? m_rawdata : nullptr;
    m_zstream.next_out = nullptr;
    m_zstream.avail_out = 0;
    m_error = false;
}

std::unique_ptr<IOChannel> copyInflater(const IOChannel& input)
{
    const auto* source = dynamic_cast<const InflaterIOChannel*>(&input);
    if (!source || source->bad() || source->eof()) return {};
    std::unique_ptr<IOChannel> copy(new InflaterIOChannel(*source));
    if (copy->bad()) return {};
    return copy;
}

static std::unique_ptr<IOChannel> copyInflaterWithReserves(const IOChannel& input,
        InflateReserve* reserves, std::size_t count, volatile std::uint32_t* profile)
{
    const auto* source = dynamic_cast<const InflaterIOChannel*>(&input);
    if (!source || source->bad() || source->eof()) return {};
    for (std::size_t i = 0; i < count; ++i) {
        if (!reserves[i].available()) continue;
        auto copy = std::make_unique<InflaterIOChannel>(*source, &reserves[i]);
        if (!copy->bad()) {
            ++profile[0];
            return copy;
        }
    }
    ++profile[1];
    return copyInflater(input);
}

std::unique_ptr<IOChannel> copyInflaterForReading(const IOChannel& input)
{
    return copyInflaterWithReserves(input, &readInflateReserve, 1, gnash_cws_read_reserve);
}

std::unique_ptr<IOChannel> copyInflaterForSound(const IOChannel& input)
{
    return copyInflaterWithReserves(input, soundInflateReserves,
        sizeof(soundInflateReserves) / sizeof(soundInflateReserves[0]), gnash_cws_sound_reserve);
}

std::unique_ptr<IOChannel> make_inflater(std::unique_ptr<IOChannel> in)""")

    if name.name == "sound_handler.h":
        text = replace_once(text, "    virtual int create_sound(std::unique_ptr<SimpleBuffer> data,", """    virtual int create_checkpoint_sound(std::unique_ptr<IOChannel> source, std::size_t length,
                                        const media::SoundInfo& sinfo);

    virtual int create_sound(std::unique_ptr<SimpleBuffer> data,""")
        return replace_once(text, "    class SimpleBuffer;", "    class SimpleBuffer;\n    class IOChannel;")

    if name.name == "sound_handler.cpp":
        return replace_once(text, "int\nsound_handler::create_sound(", """int
sound_handler::create_checkpoint_sound(std::unique_ptr<IOChannel> source, std::size_t length,
                                       const media::SoundInfo& sinfo)
{
    auto sound = std::make_unique<EmbedSound>(std::move(source), length, sinfo);
    const auto id = _sounds.size();
    _sounds.push_back(sound.get());
    sound.release();
    return id;
}

int
sound_handler::create_sound(""")

    if name.name == "EmbedSound.h":
        text = replace_once(text, '#include "SimpleBuffer.h"', '#include "IOChannel.h"\n#include "SimpleBuffer.h"')
        text = replace_once(text, "    ~EmbedSound();", """    EmbedSound(std::unique_ptr<IOChannel> source, std::size_t length, media::SoundInfo info);

    ~EmbedSound();

    const IOChannel* encodedCheckpoint() const { return _checkpoint.get(); }""")
        text = replace_once(text, "        return _buf->size();", "        return _checkpoint ? _encodedSize : _buf->size();")
        text = replace_once(text, "        return _buf->empty();", "        return size() == 0;")
        return replace_once(text, "    std::unique_ptr<SimpleBuffer> _buf;", """    std::unique_ptr<SimpleBuffer> _buf;
    std::unique_ptr<IOChannel> _checkpoint;
    std::size_t _encodedSize = 0;""")

    if name.name == "EmbedSound.cpp":
        return replace_once(text, "void\nEmbedSound::clearInstances()", """EmbedSound::EmbedSound(std::unique_ptr<IOChannel> source, std::size_t length,
        media::SoundInfo info)
    : soundinfo(std::move(info)), volume(100), _checkpoint(std::move(source)), _encodedSize(length)
{
}

void
EmbedSound::clearInstances()""")

    if name.name == "EmbedSoundInst.h":
        return replace_once(text, "    unsigned long decodingPosition;", """    unsigned long decodingPosition;

    struct EncodedBuffer;
    std::unique_ptr<EncodedBuffer> _encodedBuffer;
    const std::uint8_t* encodedInput(std::uint32_t& length);""")

    if name.name == "EmbedSoundInst.cpp":
        text = replace_once(text, '#include "SoundUtils.h"', '''#include "SoundUtils.h"
#include "audio.h"
#include "zlib_adapter.h"
#include "GnashException.h"
#include <array>
#include <cstring>
#include <new>

extern "C" {
// Refills, bytes inflated, failed reads, and backward cursor resets.
volatile std::uint32_t gnash_checkpoint_mp3_reads[4] = {};
// Active read-ahead buffers created in the fixed slots or on the heap.
volatile std::uint32_t gnash_cws_sound_buffers[2] = {};
}''')
        text = replace_once(text, "    const std::uint8_t* input = _soundDef.data(decodingPosition);", """    const std::uint8_t* input = encodedInput(inputSize);
    if (!input) {
        decodingPosition = _soundDef.size();
        loopCount = 0;
        ++gnash_checkpoint_mp3_reads[2];
        return;
    }""")
        return replace_once(text, "void\nEmbedSoundInst::decodeNextBlock()", """struct EmbedSoundInst::EncodedBuffer {
    std::unique_ptr<IOChannel> cursor;
    std::array<std::uint8_t, h1::mp3InputWindow * 4> bytes;
    std::size_t first = 0;
    std::size_t length = 0;

    static void* operator new(std::size_t size);
    static void operator delete(void* memory) noexcept;

private:
    struct Slot;
    static Slot slots[2];
};

struct EmbedSoundInst::EncodedBuffer::Slot {
    alignas(EncodedBuffer) unsigned char storage[sizeof(EncodedBuffer)];
    bool used = false;
};

EmbedSoundInst::EncodedBuffer::Slot EmbedSoundInst::EncodedBuffer::slots[2];

void* EmbedSoundInst::EncodedBuffer::operator new(std::size_t size)
{
    for (auto& slot : slots) {
        if (slot.used) continue;
        slot.used = true;
        ++gnash_cws_sound_buffers[0];
        return slot.storage;
    }
    ++gnash_cws_sound_buffers[1];
    return ::operator new(size);
}

void EmbedSoundInst::EncodedBuffer::operator delete(void* memory) noexcept
{
    for (auto& slot : slots) {
        if (slot.storage != memory) continue;
        slot.used = false;
        return;
    }
    ::operator delete(memory);
}

const std::uint8_t* EmbedSoundInst::encodedInput(std::uint32_t& length)
{
    const auto* source = _soundDef.encodedCheckpoint();
    if (!source) return _soundDef.data(decodingPosition);

    length = std::min(length, h1::mp3InputWindow);
    if (!_encodedBuffer) _encodedBuffer = std::make_unique<EncodedBuffer>();
    auto& buffer = *_encodedBuffer;
    if (decodingPosition >= buffer.first && decodingPosition - buffer.first + length <= buffer.length) {
        return buffer.bytes.data() + decodingPosition - buffer.first;
    }

    const auto wanted = std::min<std::size_t>(buffer.bytes.size(), _soundDef.size() - decodingPosition);
    std::size_t overlap = 0;
    if (decodingPosition >= buffer.first && decodingPosition - buffer.first < buffer.length) {
        const auto offset = decodingPosition - buffer.first;
        overlap = std::min<std::size_t>(wanted, buffer.length - offset);
        std::memmove(buffer.bytes.data(), buffer.bytes.data() + offset, overlap);
    }
    const auto position = source->tell() + static_cast<std::streamoff>(decodingPosition + overlap);
    try {
        if (buffer.cursor && position < buffer.cursor->tell()) {
            buffer.cursor.reset();
            ++gnash_checkpoint_mp3_reads[3];
        }
        if (!buffer.cursor) buffer.cursor = zlib_adapter::copyInflaterForSound(*source);
        if (!buffer.cursor || !buffer.cursor->seek(position)) return nullptr;
        const auto remaining = wanted - overlap;
        const auto received = buffer.cursor->read(buffer.bytes.data() + overlap, remaining);
        if (received != static_cast<std::streamsize>(remaining)) return nullptr;
        buffer.first = decodingPosition;
        buffer.length = wanted;
        ++gnash_checkpoint_mp3_reads[0];
        gnash_checkpoint_mp3_reads[1] += remaining;
        return buffer.bytes.data();
    }
    catch (const GnashException& error) {
        log_error("Could not read a compressed SWF sound: %s", error.what());
        return nullptr;
    }
}

void
EmbedSoundInst::decodeNextBlock()""")

    text = replace_once(text, '#include "tag_loaders.h"', '''#include "tag_loaders.h"
#include "zlib_adapter.h"
#include <cstdint>

extern "C" {
// Clips stored as checkpoints and their original encoded bytes.
volatile std::uint32_t gnash_checkpoint_mp3[2] = {};
}''')
    begin = text.index("        // Allocate MediaHandler::getInputPaddingSize() bytes more")
    end = text.index("        if (handler_id >= 0)", begin)
    original = text[begin:end]
    sound_info = """        // Store all the data in a SoundInfo object
        const media::SoundInfo sinfo(format, stereo, sample_rate,
                    sample_count, sample_16bit, delaySeek);

"""
    original = replace_once(original, sound_info, "")
    original = replace_once(original, "const int handler_id = handler->create_sound", "handler_id = handler->create_sound")
    return text[:begin] + """        const media::SoundInfo sinfo(format, stereo, sample_rate,
                    sample_count, sample_16bit, delaySeek);
        std::unique_ptr<IOChannel> checkpoint;
        if (format == media::AUDIO_CODEC_MP3 && dataLength >= 128 * 1024) {
            checkpoint = zlib_adapter::copyInflater(in.alignedInput());
        }

        int handler_id;
        if (checkpoint) {
            if (!in.seek(in.get_tag_end_position())) throw ParserException("Truncated encoded MP3 in CWS");
            handler_id = handler->create_checkpoint_sound(std::move(checkpoint), dataLength, sinfo);
            ++gnash_checkpoint_mp3[0];
            gnash_checkpoint_mp3[1] += dataLength;
        }
        else {
""" + "\n".join("    " + line if line else "" for line in original.rstrip("\n").splitlines()) + "\n        }\n\n" + text[end:]


def share_cws_asset_checkpoints(name, text):
    if name.name == "zlib_adapter.h":
        text = replace_once(text, '#include "dsodefs.h"', '#include "dsodefs.h"\n#include "IOChannel.h"\n#include <vector>')
        return replace_once(text, "    std::unique_ptr<IOChannel> copyInflater(const IOChannel& input);", """    std::unique_ptr<IOChannel> copyInflater(const IOChannel& input);

    enum class AssetKind { Sound, Shape, Sprite };
    using AssetValidator = bool (*)(const unsigned char*, std::size_t, void*);

    struct RetainedAsset {
        std::vector<unsigned char> resident;
        std::shared_ptr<const IOChannel> checkpoint;
        std::streampos position;
        std::size_t length;
        AssetKind kind;
        bool accepted = true;
    };

    // On compatible CWS inputs this reads the asset, with optional empty padding
    // and a small caller-owned preview. Otherwise it leaves the input untouched.
    std::shared_ptr<RetainedAsset> retainAsset(IOChannel& input, std::size_t length,
            AssetKind kind, std::size_t leading, std::size_t trailing, unsigned char* preview = nullptr,
            std::size_t previewLength = 0, AssetValidator validate = nullptr,
            void* validationContext = nullptr);""")

    if name.name == "zlib_adapter.cpp":
        text = replace_once(text, "class InflaterIOChannel", """extern "C" {
// Promoted groups, shape and sound counts, and their original encoded bytes.
volatile std::uint32_t gnash_cws_asset_groups[5] = {};
// Deferred sprites and bytes promoted to CWS checkpoints.
volatile std::uint32_t gnash_cws_sprite_groups[2] = {};
}

struct RetainedAssetGroup {
    std::shared_ptr<const IOChannel> checkpoint;
    std::vector<std::weak_ptr<RetainedAsset>> pending;
    std::size_t pendingBytes = 0;
    bool committed = false;
};

class InflaterIOChannel""")
        clone = "    InflaterIOChannel(const InflaterIOChannel& source, InflateReserve* reserve = nullptr);"
        text = replace_once(text, clone, clone + "\n    std::unique_ptr<RetainedAssetGroup> assetGroup;")
        return replace_once(text, "std::unique_ptr<IOChannel> make_inflater(std::unique_ptr<IOChannel> in)", """std::shared_ptr<RetainedAsset> retainAsset(IOChannel& input, std::size_t length,
        AssetKind kind, std::size_t leading, std::size_t trailing, unsigned char* preview,
        std::size_t previewLength, AssetValidator validate, void* validationContext)
{
    auto* source = dynamic_cast<InflaterIOChannel*>(&input);
    if (!source) return {};
    constexpr std::streamoff groupSpan = 192 * 1024;
    constexpr std::size_t groupCommitBytes = 64 * 1024;
    auto& group = source->assetGroup;
    const auto position = source->tell();
    if (!group || position < group->checkpoint->tell() || position - group->checkpoint->tell() > groupSpan) {
        group.reset();
        auto checkpoint = copyInflater(*source);
        if (!checkpoint) return {};
        group = std::make_unique<RetainedAssetGroup>();
        group->checkpoint = std::move(checkpoint);
    }

    auto asset = std::make_shared<RetainedAsset>();
    asset->position = position;
    asset->length = length;
    asset->kind = kind;
    if (!group->committed && group->pendingBytes + length >= groupCommitBytes) {
        group->pendingBytes = 0;
        for (const auto& weak : group->pending) {
            if (const auto current = weak.lock()) group->pendingBytes += current->length;
        }
    }
    const bool keepResident = !group->committed && group->pendingBytes + length < groupCommitBytes;
    if (validate || keepResident) {
        asset->resident.resize(leading + length + trailing);
        const auto payload = asset->resident.data() + leading;
        if (source->read(payload, length) != static_cast<std::streamsize>(length)) {
            throw ParserException("Truncated retained CWS asset");
        }
        if (previewLength) std::copy_n(payload, previewLength, preview);
        if (validate && !validate(payload, length, validationContext)) {
            asset->accepted = false;
            return asset;
        }
    }
    if (keepResident) {
        group->pending.emplace_back(asset);
        group->pendingBytes += length;
        return asset;
    }

    if (!validate && ((previewLength && source->read(preview, previewLength) != static_cast<std::streamsize>(previewLength)) ||
            !source->seek(position + static_cast<std::streamoff>(length)))) {
        throw ParserException("Truncated retained CWS asset");
    }

    const auto promote = [&](RetainedAsset& current) {
        current.checkpoint = group->checkpoint;
        std::vector<unsigned char>().swap(current.resident);
        if (current.kind == AssetKind::Sprite) {
            ++gnash_cws_sprite_groups[0];
            gnash_cws_sprite_groups[1] += current.length;
        }
        else {
            const bool shape = current.kind == AssetKind::Shape;
            ++gnash_cws_asset_groups[shape ? 1 : 2];
            gnash_cws_asset_groups[shape ? 3 : 4] += current.length;
        }
    };
    if (!group->committed) {
        for (const auto& weak : group->pending) {
            if (const auto current = weak.lock()) promote(*current);
        }
        std::vector<std::weak_ptr<RetainedAsset>>().swap(group->pending);
        group->committed = true;
        ++gnash_cws_asset_groups[0];
    }
    promote(*asset);
    return asset;
}

std::unique_ptr<IOChannel> make_inflater(std::unique_ptr<IOChannel> in)""")

    if name.name == "DefineShapeTag.cpp":
        text = replace_once(text, '#include "audio.h"', '#include "audio.h"\n#include "zlib_adapter.h"\n#include <array>')
        text = replace_once(text, 'extern "C" {\n// Definitions kept encoded', 'extern "C" {\nextern bool gnash_share_cws_assets;\n// Definitions kept encoded')
        text = replace_once(text, '    if (end >= begin && end - begin >= 512 && end - begin <= 512 * 1024) {',
            '''    // Small definitions can share a checkpoint too, instead of retaining
    // an expanded edge list before the shape is ever placed on the stage.
    const auto minimum = gnash_share_cws_assets ? 64 : 512;
    if (end >= begin && end - begin >= minimum && end - begin <= 512 * 1024) {''')
        begin = text.index("    Deferred(SWFStream& in, TagType tag, const RunResources& r, unsigned length)")
        end = text.index("    static std::vector<unsigned char> readTag", begin)
        text = text[:begin] + """    Deferred(SWFStream& in, TagType type, const RunResources& r, unsigned size, ShapeRecord& shape)
        : resources(r), tag(type), length(size)
    {
        constexpr unsigned maximumRectBytes = 17;
        const auto prefixLength = std::min(size, maximumRectBytes);
        std::array<unsigned char, maximumRectBytes> prefix;
        if (gnash_share_cws_assets) {
            retained = zlib_adapter::retainAsset(in.alignedInput(), length, zlib_adapter::AssetKind::Shape,
                                                h1::bufferedTagHeaderSize, 0, prefix.data(), prefixLength);
        }
        if (!retained) {
            resident = readTag(in, tag, length);
            std::copy_n(resident.data() + h1::bufferedTagHeaderSize, prefixLength, prefix.data());
        }
        std::vector<unsigned char> preview(h1::bufferedTagHeaderSize + prefixLength);
        h1::writeBufferedTagHeader(preview.data(), tag, prefixLength);
        std::copy_n(prefix.data(), prefixLength, preview.data() + h1::bufferedTagHeaderSize);
        h1::BufferedSwfStream bytes(std::move(preview));
        SWFStream header(&bytes);
        header.open_tag();
        shape.setBounds(readRect(header));
    }

    std::vector<unsigned char> open()
    {
        if (!retained) return std::move(resident);
        auto asset = std::move(retained);
        auto data = std::move(asset->resident);
        if (asset->checkpoint) {
            auto cursor = zlib_adapter::copyInflater(*asset->checkpoint);
            data.resize(h1::bufferedTagHeaderSize + length);
            if (!cursor || !cursor->seek(asset->position) ||
                    cursor->read(data.data() + h1::bufferedTagHeaderSize, length) !=
                        static_cast<std::streamsize>(length)) {
                throw ParserException("Could not reopen retained CWS shape");
            }
        }
        h1::writeBufferedTagHeader(data.data(), tag, length);
        return data;
    }

""" + text[end:]
        text = replace_once(text, """    h1::BufferedSwfStream bytes;
    const RunResources& resources;""", """    std::vector<unsigned char> resident;
    std::shared_ptr<zlib_adapter::RetainedAsset> retained;
    const RunResources& resources;
    TagType tag;
    unsigned length;""")
        text = replace_once(text, """    : DefinitionTag(id), _source(m.deferredShapeSource()),
      _deferred(std::make_unique<Deferred>(in, tag, r, length))
{
    // Bounds are needed for clipping and bBox tests even before the first draw.
    SWFStream header(&_deferred->bytes);
    header.open_tag();
    _shape.setBounds(readRect(header));
    _deferred->bytes.seek(0);""", """    : DefinitionTag(id), _source(m.deferredShapeSource())
{
    // Bounds are available even while the interior stays encoded.
    _deferred = std::make_unique<Deferred>(in, tag, r, length, _shape);""")
        return replace_once(text, "        SWFStream input(&pending->bytes);",
                            "        h1::BufferedSwfStream encoded(pending->open());\n        SWFStream input(&encoded);")

    if name.name == "sound_handler.h":
        text = replace_once(text, "    class IOChannel;", "    class IOChannel;\n    namespace zlib_adapter { struct RetainedAsset; }")
        return replace_once(text, "    virtual int create_checkpoint_sound", """    int create_retained_sound(std::shared_ptr<zlib_adapter::RetainedAsset> asset,
                              const media::SoundInfo& sinfo);

    virtual int create_checkpoint_sound""")
    if name.name == "sound_handler.cpp":
        return replace_once(text, "int\nsound_handler::create_checkpoint_sound", """int
sound_handler::create_retained_sound(std::shared_ptr<zlib_adapter::RetainedAsset> asset,
                                     const media::SoundInfo& sinfo)
{
    auto sound = std::make_unique<EmbedSound>(std::move(asset), sinfo);
    const auto id = _sounds.size();
    _sounds.push_back(sound.get());
    sound.release();
    return id;
}

int
sound_handler::create_checkpoint_sound""")
    if name.name == "EmbedSound.h":
        text = replace_once(text, '#include "IOChannel.h"', '#include "zlib_adapter.h"')
        text = replace_once(text, "    ~EmbedSound();", """    EmbedSound(std::shared_ptr<zlib_adapter::RetainedAsset> asset, media::SoundInfo info);

    ~EmbedSound();""")
        text = replace_once(text, "    const IOChannel* encodedCheckpoint() const { return _checkpoint.get(); }", """    const IOChannel* encodedCheckpoint() const {
        return _retained ? _retained->checkpoint.get() : _checkpoint.get();
    }

    std::streampos encodedPosition() const {
        return _retained ? _retained->position : _checkpoint->tell();
    }""")
        text = replace_once(text, "        return _checkpoint ? _encodedSize : _buf->size();",
                            "        return _retained ? _retained->length : _checkpoint ? _encodedSize : _buf->size();")
        text = replace_once(text, "        return _buf->data();",
                            "        return _retained ? _retained->resident.data() : _buf->data();")
        text = replace_once(text, "        assert(pos < _buf->size());\n        return _buf->data()+pos;",
                            "        assert(pos < size());\n        return data() + pos;")
        return replace_once(text, "    std::unique_ptr<IOChannel> _checkpoint;",
                            "    std::unique_ptr<IOChannel> _checkpoint;\n    std::shared_ptr<zlib_adapter::RetainedAsset> _retained;")
    if name.name == "EmbedSound.cpp":
        return replace_once(text, "void\nEmbedSound::clearInstances()", """EmbedSound::EmbedSound(std::shared_ptr<zlib_adapter::RetainedAsset> asset, media::SoundInfo info)
    : soundinfo(std::move(info)), volume(100), _retained(std::move(asset))
{
}

void
EmbedSound::clearInstances()""")
    if name.name == "EmbedSoundInst.cpp":
        return replace_once(text, "const auto position = source->tell() +", "const auto position = _soundDef.encodedPosition() +")

    text = replace_once(text, "extern \"C\" {\n// Clips stored as checkpoints", "extern \"C\" {\nextern bool gnash_share_cws_assets;\n// Clips stored as checkpoints")
    text = replace_once(text, "        std::unique_ptr<IOChannel> checkpoint;", """        std::shared_ptr<zlib_adapter::RetainedAsset> retained;
        if (gnash_share_cws_assets && format == media::AUDIO_CODEC_MP3 &&
                dataLength >= 8 * 1024 && dataLength < 128 * 1024) {
            const auto* mh = r.mediaHandler();
            const auto padding = mh ? mh->getInputPaddingSize() : 0;
            retained = zlib_adapter::retainAsset(in.alignedInput(), dataLength,
                                                zlib_adapter::AssetKind::Sound, 0, padding);
        }
        std::unique_ptr<IOChannel> checkpoint;""")
    return replace_once(text, "        if (checkpoint) {", """        if (retained) {
            handler_id = handler->create_retained_sound(std::move(retained), sinfo);
        }
        else if (checkpoint) {""")


def defer_sprite_timelines(name, text):
    if name.name == "sprite_definition.h":
        text = replace_once(text, "\tvoid read(SWFStream& in, const RunResources& runResources);",
                            """\tvoid read(SWFStream& in, const RunResources& runResources);
    void materialize() const;
    struct Deferred;
    mutable std::unique_ptr<Deferred> _deferred;""")
        text = replace_once(text, "virtual size_t\tget_loading_frame() const { return m_loading_frame; }",
                            "virtual size_t\tget_loading_frame() const { materialize(); return m_loading_frame; }")
        return replace_once(text, "\t\t// TODO: return false on timeout\n\t\twhile ( m_loading_frame < framenum )",
                            "\t\tmaterialize();\n\t\t// TODO: return false on timeout\n\t\twhile ( m_loading_frame < framenum )")

    text = replace_once(text, '#include "SWFParser.h"', '''#include "SWFParser.h"
#include "SWFMovieDefinition.h"
#include "buffered_swf_stream.h"
#include "GnashException.h"
#include "zlib_adapter.h"
#include "audio.h"''')
    text = replace_once(text, "namespace gnash {\n\nDisplayObject*", """extern "C" {
extern bool gnash_share_cws_assets;
extern bool gnash_defer_sprite_timelines;
// Deferred sprites, their bytes, first-use decodes, decoded bytes, and eager fallbacks.
volatile std::uint32_t gnash_deferred_sprites[5] = {};
// Sprites with bound event sounds, first-use decodes, and unresolved references.
volatile std::uint32_t gnash_deferred_sprite_sounds[3] = {};
}

namespace gnash {

namespace {
unsigned spriteU16(const unsigned char* bytes)
{
    return unsigned(bytes[0]) | (unsigned(bytes[1]) << 8);
}

struct SpriteTimelineValidation {
    const SWFMovieDefinition& movie;
    bool boundSound = false;
    bool unresolvedSound = false;
};

bool validateDeferredSprite(const unsigned char* data, std::size_t length, void* context)
{
    auto& validation = *static_cast<SpriteTimelineValidation*>(context);
    // Asset data starts with the sprite frame count, then local timeline tags.
    std::size_t pos = 2;
    while (pos <= length && length - pos >= 2) {
        const auto header = spriteU16(data + pos);
        pos += 2;
        const auto type = static_cast<SWF::TagType>(header >> 6);
        std::uint32_t size = header & 63;
        if (size == 63) {
            if (length - pos < 4) return false;
            size = spriteU16(data + pos) | (std::uint32_t(spriteU16(data + pos + 2)) << 16);
            pos += 4;
        }
        if (size > length - pos) return false;
        switch (type) {
        case SWF::END:
            return size == 0 && pos == length;
        case SWF::SHOWFRAME:
            if (size) return false;
            break;
        case SWF::PLACEOBJECT:
        case SWF::REMOVEOBJECT:
        case SWF::DOACTION:
        case SWF::PLACEOBJECT2:
        case SWF::REMOVEOBJECT2:
        case SWF::FRAMELABEL:
        case SWF::PLACEOBJECT3:
            break;
        case SWF::STARTSOUND:
            if (size < 3) return false;
            // The root dictionary only inserts sound IDs. Existing bindings
            // survive later tags, but a missing ID must keep its eager lookup.
            if (!validation.movie.get_sound_sample(spriteU16(data + pos))) {
                validation.unresolvedSound = true;
                return false;
            }
            validation.boundSound = true;
            break;
        case SWF::SOUNDSTREAMHEAD:
        case SWF::SOUNDSTREAMHEAD2:
            // Empty stream headers cannot feed audio. Actual stream data or
            // a tag with movie-wide side effects uses the eager path.
            if (size != 4 || spriteU16(data + pos + 2) || (data[pos + 1] >> 4) == 2) return false;
            break;
        default:
            return false;
        }
        pos += size;
    }
    return false;
}
}

struct sprite_definition::Deferred {
    Deferred(SWFStream& in, const RunResources& runResources, std::size_t size,
             const SWFMovieDefinition& movie)
        : resources(runResources), length(size)
    {
        unsigned char frameCount[2];
        SpriteTimelineValidation validation{movie};
        if (gnash_share_cws_assets) {
            retained = zlib_adapter::retainAsset(in.alignedInput(), length, zlib_adapter::AssetKind::Sprite,
                    h1::bufferedTagHeaderSize, 0, frameCount, sizeof(frameCount), validateDeferredSprite,
                    &validation);
        }
        if (retained) {
            eligible = retained->accepted;
        }
        else {
            bytes.resize(h1::bufferedTagHeaderSize + length);
            auto* payload = bytes.data() + h1::bufferedTagHeaderSize;
            if (in.read(reinterpret_cast<char*>(payload), length) != length) {
                throw ParserException("Truncated sprite timeline");
            }
            std::copy_n(payload, sizeof(frameCount), frameCount);
            eligible = validateDeferredSprite(payload, length, &validation);
        }
        frames = spriteU16(frameCount);
        hasBoundSound = validation.boundSound;
        if (validation.unresolvedSound) ++gnash_deferred_sprite_sounds[2];
    }

    std::vector<unsigned char> open()
    {
        auto asset = std::move(retained);
        auto encoded = asset ? std::move(asset->resident) : std::move(bytes);
        if (asset && asset->checkpoint) {
            const auto cursor = zlib_adapter::copyInflaterForReading(*asset->checkpoint);
            encoded.resize(h1::bufferedTagHeaderSize + length);
            if (!cursor || !cursor->seek(asset->position) ||
                    cursor->read(encoded.data() + h1::bufferedTagHeaderSize, length) !=
                        static_cast<std::streamsize>(length)) {
                throw ParserException("Could not reopen deferred sprite timeline");
            }
        }
        h1::writeBufferedTagHeader(encoded.data(), SWF::DEFINESPRITE, length);
        return encoded;
    }

    std::vector<unsigned char> bytes;
    std::shared_ptr<zlib_adapter::RetainedAsset> retained;
    const RunResources& resources;
    std::size_t length;
    std::size_t frames;
    bool eligible;
    bool hasBoundSound;
};

void sprite_definition::materialize() const
{
    if (!_deferred) return;
    const auto pending = std::move(_deferred);
    h1::serviceAudioDuringWork();
    h1::BufferedSwfStream bytes(pending->open());
    SWFStream input(&bytes);
    input.open_tag();
    // Definitions are allocated mutable; all public consumers hold a const view.
    const_cast<sprite_definition*>(this)->read(input, pending->resources);
    ++gnash_deferred_sprites[2];
    gnash_deferred_sprites[3] += pending->length;
    if (pending->hasBoundSound) ++gnash_deferred_sprite_sounds[1];
    h1::serviceAudioDuringWork();
}

DisplayObject*""")
    text = replace_once(text, "    // Should not call MovieClip constructor (probably), but should",
                            "    materialize();\n    // Should not call MovieClip constructor (probably), but should")
    text = replace_once(text, """movie_definition::PlayListView sprite_definition::getPlaylist(size_t frame) const
{
""", """movie_definition::PlayListView sprite_definition::getPlaylist(size_t frame) const
{
    materialize();
""")
    text = replace_once(text, "    NamedFrameMap::const_iterator it = _namedFrames.find(label);",
                            "    materialize();\n    NamedFrameMap::const_iterator it = _namedFrames.find(label);")
    return replace_once(text, "\tread(in, runResources);\n}", """    const auto position = in.tell();
    const auto end = in.get_tag_end_position();
    const auto* root = gnash_defer_sprite_timelines ? dynamic_cast<const SWFMovieDefinition*>(&m) : nullptr;
    if (root && end >= position && end - position >= 64 && end - position <= 256 * 1024) {
        auto pending = std::make_unique<Deferred>(in, runResources, end - position, *root);
        if (pending->eligible) {
            m_frame_count = pending->frames;
            ++gnash_deferred_sprites[0];
            gnash_deferred_sprites[1] += pending->length;
            if (pending->hasBoundSound) ++gnash_deferred_sprite_sounds[0];
            _deferred = std::move(pending);
        }
        else {
            ++gnash_deferred_sprites[4];
            h1::BufferedSwfStream bytes(pending->open());
            SWFStream input(&bytes);
            input.open_tag();
            read(input, runResources);
        }
        return;
    }
\tread(in, runResources);
}""")


def pack_sprite_timelines(name, text):
    if name.name == "movie_definition.h":
        text = replace_once(text, "\ttypedef std::vector<boost::intrusive_ptr<SWF::ControlTag> > PlayList;", """    typedef std::vector<boost::intrusive_ptr<SWF::ControlTag> > PlayList;

    class PlayListView {
    public:
        using const_iterator = const PlayList::value_type*;
        PlayListView() = default;
        PlayListView(const_iterator first, size_t count) : first_(first), count_(count) {}
        explicit operator bool() const { return count_ != 0; }
        const_iterator begin() const { return first_; }
        const_iterator end() const { return count_ ? first_ + count_ : first_; }
        size_t size() const { return count_; }
    private:
        const_iterator first_ = nullptr;
        size_t count_ = 0;
    };""")
        begin = text.index("\t/// @return NULL if no execute tags")
        end = text.index("\n\n\ttypedef std::pair<int, std::string> ImportSpec;", begin)
        return text[:begin] + """    /// Return a view of that frame's tags in their original order.
    virtual PlayListView getPlaylist(size_t /*frame_number*/) const { return {}; }
""" + text[end:]

    if name.name == "SWFMovieDefinition.h":
        text = replace_once(text, "    virtual const PlayList* getPlaylist(size_t frame_number) const {",
                            "    PlayListView getPlaylist(size_t frame_number) const override {")
        return replace_once(text, """        if ( it == m_playlist.end() ) return nullptr;
        else return &(it->second);""", """        if (it == m_playlist.end()) return {};
        return PlayListView(it->second.data(), it->second.size());""")

    if name.name == "MovieClip.cpp":
        text = replace_once(text, "const PlayList* playlist = _def->getPlaylist(frame_number);",
                            "const auto playlist = _def->getPlaylist(frame_number);")
        text = replace_once(text, """        PlayList::const_iterator it = playlist->begin();
        const PlayList::const_iterator e = playlist->end();
        for (; it != e; ++it) {
            (*it)->executeActions(this, _displayList);""", """        for (const auto& tag : playlist) {
            tag->executeActions(this, _displayList);""")
        text = replace_once(text, "const PlayList* playlist = _def->getPlaylist(frame);",
                            "const auto playlist = _def->getPlaylist(frame);")
        text = replace_once(text, "                playlist->size(), frame + 1, get_frame_count(),",
                            "                playlist.size(), frame + 1, get_frame_count(),")
        return replace_once(text, "        for (const auto& item : *playlist) {",
                            "        for (const auto& item : playlist) {")

    if name.name == "sprite_definition.h":
        text = replace_once(text, """\tvirtual void addControlTag(boost::intrusive_ptr<SWF::ControlTag> c)
\t{
\t\tm_playlist[m_loading_frame].push_back(c);
\t}""", "    void addControlTag(boost::intrusive_ptr<SWF::ControlTag> tag) override;")
        text = replace_once(text, """\ttypedef std::map<size_t, PlayList> PlayListMap;

\t/// movie control events for each frame.
\tPlayListMap m_playlist;""", """    struct FrameStart {
        size_t frame;
        size_t tag;
    };

    // A completed sprite owns a flat immutable tag array. Empty frames need no entry.
    std::vector<FrameStart> _frameStarts;
    PlayList _frameTags;""")
        start = text.index("\tconst PlayList* getPlaylist(size_t frame_number) const")
        end = text.index("\n\tvirtual const std::string& get_url()", start)
        return text[:start] + "    PlayListView getPlaylist(size_t frame_number) const override;\n" + text[end:]

    text = replace_once(text, "#include <cassert>", """#include <cassert>
#include <algorithm>
#include <utility>

extern "C" {
// Nonempty sprites, nonempty frames, tag pointers, allocated array bytes, and frames parsed.
volatile std::uint32_t gnash_sprite_frames[5] = {};
}""")
    text = replace_once(text, "sprite_definition::~sprite_definition()\n{\n}", """sprite_definition::~sprite_definition()
{
}

void sprite_definition::addControlTag(boost::intrusive_ptr<SWF::ControlTag> tag)
{
    const bool newFrame = _frameStarts.empty() || _frameStarts.back().frame != m_loading_frame;
    if (newFrame) _frameStarts.push_back({m_loading_frame, _frameTags.size()});
    try {
        _frameTags.push_back(std::move(tag));
    }
    catch (...) {
        if (newFrame) _frameStarts.pop_back();
        throw;
    }
}

movie_definition::PlayListView sprite_definition::getPlaylist(size_t frame) const
{
    auto it = _frameStarts.begin();
    const auto end = _frameStarts.end();
    if (frame < _frameStarts.size() && _frameStarts[frame].frame == frame) {
        it += frame;
    }
    else {
        it = std::lower_bound(it, end, frame,
            [](const FrameStart& entry, size_t number) { return entry.frame < number; });
        if (it == end || it->frame != frame) return {};
    }
    const size_t next = it + 1 == end ? _frameTags.size() : (it + 1)->tag;
    return PlayListView(_frameTags.data() + it->tag, next - it->tag);
}""")
    return replace_once(text, "    parser.read(tag_end - in.tell());", """    parser.read(tag_end - in.tell());

    if (!_frameStarts.empty()) ++gnash_sprite_frames[0];
    gnash_sprite_frames[1] += _frameStarts.size();
    gnash_sprite_frames[2] += _frameTags.size();
    gnash_sprite_frames[3] += _frameStarts.capacity() * sizeof(FrameStart) +
        _frameTags.capacity() * sizeof(PlayList::value_type);
    gnash_sprite_frames[4] += m_loading_frame;""")


def compact_ratio_moves(text):
    text = replace_once(text, '#include "utility.h"', '''#include "utility.h"
#include "buffered_swf_stream.h"

extern "C" { extern volatile std::uint32_t gnash_ratio_moves[4]; }''')
    text = replace_once(text, "namespace SWF {\n\nPlaceObject2Tag::PlaceObject2Tag", """namespace SWF {

namespace {

class RatioMoveTag final : public DisplayListTag {
public:
    RatioMoveTag(std::uint16_t depth, std::uint16_t ratio)
        : DisplayListTag(depth + DisplayObject::staticDepthOffset), ratio_(ratio) {}

    void executeState(MovieClip*, DisplayList& list) const override {
        ++gnash_ratio_moves[1];
        auto ratio = ratio_;
        list.moveDisplayObject(getDepth(), nullptr, nullptr, &ratio);
    }

private:
    std::uint16_t ratio_;
};

} // anonymous namespace

PlaceObject2Tag::PlaceObject2Tag""")
    text = replace_once(text, "    boost::intrusive_ptr<PlaceObject2Tag> ch(new PlaceObject2Tag(m));", """    const auto start = in.tell();
    const auto end = in.get_tag_end_position();
    if (tag == SWF::PLACEOBJECT2 && end >= start && end - start == 5) {
        unsigned char fields[5];
        if (in.read(reinterpret_cast<char*>(fields), sizeof(fields)) != sizeof(fields)) {
            throw ParserException("Truncated short PlaceObject2 record");
        }
        if (fields[0] == (MOVE_MASK | HAS_RATIO_MASK)) {
            const auto depth = std::uint16_t(fields[1] | (unsigned(fields[2]) << 8));
            const auto ratio = std::uint16_t(fields[3] | (unsigned(fields[4]) << 8));
            m.addControlTag(boost::intrusive_ptr<ControlTag>(new RatioMoveTag(depth, ratio)));
            ++gnash_ratio_moves[0];
            gnash_ratio_moves[2] = sizeof(RatioMoveTag);
            gnash_ratio_moves[3] = sizeof(PlaceObject2Tag);
            return;
        }

        // Reuse the usual parser for other 5-byte records without rewinding compressed SWFs.
        std::vector<unsigned char> data(h1::bufferedTagHeaderSize + sizeof(fields));
        h1::writeBufferedTagHeader(data.data(), tag, sizeof(fields));
        std::copy_n(fields, sizeof(fields), data.data() + h1::bufferedTagHeaderSize);
        h1::BufferedSwfStream bytes(std::move(data));
        SWFStream buffered(&bytes);
        buffered.open_tag();
        boost::intrusive_ptr<PlaceObject2Tag> ch(new PlaceObject2Tag(m));
        ch->read(buffered, tag);
        m.addControlTag(ch);
        return;
    }

    boost::intrusive_ptr<PlaceObject2Tag> ch(new PlaceObject2Tag(m));""")
    return text + '''\nextern "C" {
// Records compacted, records executed, compact bytes per record, and original bytes per record.
volatile std::uint32_t gnash_ratio_moves[4] = {};
}
'''


def pack_optional_place_data(name, text):
    if name.name == "PlaceObject2Tag.h":
        text = replace_once(text, "#include <string>", "#include <memory>\n#include <string>")
        text = replace_once(text, "    const std::string& getName() const { return m_name; }",
                            "    const std::string& getName() const;")
        text = replace_once(text, "    const EventHandlers& getEventHandlers() const { return _eventHandlers; }",
                            "    const EventHandlers& getEventHandlers() const;")
        text = replace_once(text, "    std::string m_name;\n", "")
        return replace_once(text, "    ActionBuffers _actionBuffers;\n\n    EventHandlers _eventHandlers;", """    struct Extras {
        std::string name;
        ActionBuffers actions;
        EventHandlers events;
    };
    Extras& extras();
    std::unique_ptr<Extras> _extras;""")

    text = replace_once(text, "namespace gnash {\nnamespace SWF {", """extern "C" {
// Full tags created, optional fields allocated, and the two object sizes.
volatile std::uint32_t gnash_place_fields[4] = {};
}

namespace gnash {
namespace SWF {""")
    text = replace_once(text, """    _movie_def(def)
{
}""", """    _movie_def(def)
{
    ++gnash_place_fields[0];
    gnash_place_fields[2] = sizeof(PlaceObject2Tag);
    gnash_place_fields[3] = sizeof(Extras);
}

PlaceObject2Tag::Extras& PlaceObject2Tag::extras()
{
    if (!_extras) {
        _extras = std::make_unique<Extras>();
        ++gnash_place_fields[1];
    }
    return *_extras;
}

const std::string& PlaceObject2Tag::getName() const
{
    if (_extras) return _extras->name;
    static const std::string empty;
    return empty;
}

const PlaceObject2Tag::EventHandlers& PlaceObject2Tag::getEventHandlers() const
{
    if (_extras) return _extras->events;
    static const EventHandlers empty;
    return empty;
}""")
    text = replace_once(text, "    const int movie_version = _movie_def.get_version();",
                        "    auto& extra = extras();\n    const int movie_version = _movie_def.get_version();")
    text = replace_once(text, "_actionBuffers.push_back(action.release());",
                        "extra.actions.push_back(action.release());")
    text = replace_once(text, "// _actionBuffers. A case of remote ownership, but both",
                        "// the action buffer list. A case of remote ownership, but both")
    text = replace_once(text, "action_buffer& thisAction = _actionBuffers.back();",
                        "action_buffer& thisAction = extra.actions.back();")
    text = replace_once(text, "_eventHandlers.push_back(ev.release());",
                        "extra.events.push_back(ev.release());")
    if text.count("in.read_string(m_name);") != 2:
        raise ValueError("Unexpected placement name fields")
    text = text.replace("in.read_string(m_name);", "in.read_string(extras().name);")
    text = replace_once(text, "m_name.c_str()", "getName().c_str()")
    return replace_once(text, ', m_name);', ', getName());')


def resume_swf_loading(name, text):
    if name.name == "SWFParser.h":
        text = replace_once(text, '#include "SWF.h"', '#include "SWF.h"\n#include "SWFStream.h"')
        text = replace_once(text, "        _stream(in),", "        _stream(in),\n        _start(in.tell()),")
        text = replace_once(text, "    bool read(std::streamsize bytes);",
                            "    bool read(std::streamsize bytes, std::size_t stopFrame = 0);")
        return replace_once(text, "    SWFStream& _stream;", "    SWFStream& _stream;\n    const std::size_t _start;")

    if name.name == "SWFParser.cpp":
        text = replace_once(text, "SWFParser::read(std::streamsize bytes)", "SWFParser::read(std::streamsize bytes, std::size_t stopFrame)")
        text = replace_once(text, "        const size_t startPos = _stream.tell();\n        \n", "")
        text = replace_once(text, "            _nextTagEnd = openTag() - startPos;", "            _nextTagEnd = openTag() - _start;")
        text = replace_once(text, """            if (_tag == SWF::END) {
                closeTag();
                return false;""", """            if (_tag == SWF::END) {
                closeTag();
                _bytesRead = _stream.tell() - _start;
                return false;""")
        return replace_once(text, """        _bytesRead += position - startPos;
        gnashH1ReportSwfProgress(_md, position);""", """        _bytesRead = position - _start;
        gnashH1ReportSwfProgress(_md, position);
        if (stopFrame && _tag == SWF::SHOWFRAME && _md->get_loading_frame() >= stopFrame) return true;""")

    if name.name == "SWFMovieDefinition.h":
        text = replace_once(text, "    class SWFStream;", "    class SWFStream;\n    class SWFParser;")
        text = replace_once(text, "    void read_all_swf();", """    void read_all_swf();

    // The H1 playback loop advances this parser between input and audio servicing.
    bool startH1ProgressiveLoad();
    bool pumpH1ProgressiveLoad(std::size_t bytes, std::size_t stopFrame = 0);""")
        return replace_once(text, "    std::unique_ptr<SWFStream> _str;",
                            """    std::unique_ptr<SWFStream> _str;
    std::unique_ptr<SWFParser> _h1Parser;
    std::size_t _h1ParseStart = 0;
    std::size_t _h1ParseOffered = 0;""")

    if name.name == "SWFMovieDefinition.cpp":
        text = replace_once(text, """SWFMovieDefinition::ensure_frame_loaded(size_t framenum) const
{
""", """SWFMovieDefinition::ensure_frame_loaded(size_t framenum) const
{
    // The playback loop, rather than a loader fiber, makes progress on this stream.
    if (_h1ParseStart) return framenum <= _frames_loaded.load();
""")
        text = replace_once(text, """            if (!parser.read(std::min<size_t>(left, chunkSize))) break;

            left -= parser.bytesRead();""", """            const auto chunk = std::min(left, chunkSize);
            if (!parser.read(chunk)) break;

            left -= chunk;""")
        return replace_once(text, """size_t
SWFMovieDefinition::get_loading_frame() const""", """bool
SWFMovieDefinition::startH1ProgressiveLoad()
{
    assert(_str && !_h1Parser && !get_loading_frame());
    _h1ParseStart = _h1ParseOffered = _str->tell();
    if (_h1ParseStart >= _swf_end_pos) return false;
    _h1Parser = std::make_unique<SWFParser>(*_str, this, _runResources);
    while (!get_loading_frame() && pumpH1ProgressiveLoad(64 * 1024, 1)) {}
    return get_loading_frame() != 0;
}

bool
SWFMovieDefinition::pumpH1ProgressiveLoad(std::size_t bytes, std::size_t stopFrame)
{
    if (!_h1Parser) return false;
    const auto chunk = std::min<std::size_t>(bytes, _swf_end_pos - _h1ParseOffered);
    _h1ParseOffered += chunk;
    const bool more = _h1Parser->read(chunk, stopFrame);
    setBytesLoaded(_h1ParseStart + _h1Parser->bytesRead());
    if (!more || (_h1ParseOffered == _swf_end_pos && (!stopFrame || get_loading_frame() < stopFrame))) {
        _h1Parser.reset();
        _str->consumeInput();
        return false;
    }
    return true;
}

size_t
SWFMovieDefinition::get_loading_frame() const""")

    return replace_once(text, """    const size_t frame_count = get_loaded_frames(); 
    if (++_currentFrame >= frame_count) {""", """    const size_t frame_count = get_loaded_frames();
    if (_currentFrame + 1 >= frame_count && frame_count < get_frame_count()) return;
    if (++_currentFrame >= frame_count) {""")


def defer_jpegs(name, text):
    if name.as_posix() == "libcore/swf/DefineBitsTag.cpp":
        text = replace_once(text, '#include "gnashconfig.h"',
                            '#include "librender/agg/Renderer_agg_bitmap.h"\n#include "gnashconfig.h"')
        text = replace_once(text, "    std::unique_ptr<image::GnashImage> readLossless(SWFStream& in, TagType tag);",
                            """    std::unique_ptr<image::GnashImage> readLossless(SWFStream& in, TagType tag);

    std::unique_ptr<image::GnashImage> decodeDeferredJpeg3(std::unique_ptr<IOChannel> data)
    {
        SWFStream in(data.get());
        const auto tag = in.open_tag();
        auto image = readDefineBitsJpeg3(in, tag);
        in.close_tag();
        return image;
    }""")
        return replace_once(text, """    std::unique_ptr<image::GnashImage> im;

    switch (tag) {""", """    // Keep large standalone JPEGs compressed until their pixels are used.
    const auto start = in.tell();
    const auto end = in.get_tag_end_position();
    const bool hasAlpha = tag == SWF::DEFINEBITSJPEG3;
    if (gnash_defer_jpeg2 && (tag == SWF::DEFINEBITSJPEG2 || hasAlpha) && r.renderer() &&
            end >= start && end - start >= 8192 && end - start <= 512 * 1024) {
        const unsigned length = end - start;
        const unsigned markerOffset = hasAlpha ? 4 : 0;
        const unsigned probeLength = markerOffset + 2;
        unsigned char prefix[6] = {};
        const auto read = in.read(reinterpret_cast<char*>(prefix), probeLength);
        const std::uint32_t jpegLength = std::uint32_t(prefix[0]) | std::uint32_t(prefix[1]) << 8 |
                std::uint32_t(prefix[2]) << 16 | std::uint32_t(prefix[3]) << 24;
        if (read == probeLength && prefix[markerOffset] == 0xff && prefix[markerOffset + 1] == 0xd8 &&
                (!hasAlpha || (jpegLength >= 3 && jpegLength < length - markerOffset))) {
            // JPEG3 reuses the original bounded SWF decoder with a reconstructed tag header.
            const unsigned headerSize = hasAlpha ? h1::bufferedTagHeaderSize : 0;
            std::vector<unsigned char> bytes(length + headerSize);
            if (hasAlpha) {
                h1::writeBufferedTagHeader(bytes.data(), tag, length);
            }
            auto* payload = bytes.data() + headerSize;
            std::copy_n(prefix, probeLength, payload);
            if (in.read(reinterpret_cast<char*>(payload + probeLength), length - probeLength) != length - probeLength) {
                throw ParserException("Truncated deferred JPEG bitmap");
            }
            auto decoder = hasAlpha ? decodeDeferredJpeg3 : nullptr;
            auto stream = std::make_unique<h1::BufferedSwfStream>(std::move(bytes));
            m.addBitmap(id, boost::intrusive_ptr<CachedBitmap>(new agg_bitmap_info(std::move(stream), decoder)));
            auto* profile = hasAlpha ? gnash_deferred_jpeg3 : gnash_deferred_jpeg2;
            ++profile[0];
            profile[1] += length;
            return;
        }
        if (!in.seek(start)) throw ParserException("Could not rewind JPEG format probe");
    }

    std::unique_ptr<image::GnashImage> im;

    switch (tag) {""")

    text = replace_once(text, '#include "CachedBitmap.h"',
                        '#include "CachedBitmap.h"\n#include "GnashException.h"\n#include "deferred_jpeg.h"')
    start = text.index("    image::GnashImage& image() {")
    end = text.index("\n};", start)
    return text[:start] + """    using DeferredDecoder = std::unique_ptr<image::GnashImage> (*)(std::unique_ptr<IOChannel>);

    agg_bitmap_info(std::unique_ptr<IOChannel> jpeg, DeferredDecoder decoder)
        : _deferred(std::move(jpeg)), _decodeDeferred(decoder), _bpp(decoder ? 32 : 24) {}

    image::GnashImage& image() {
        assert(!disposed());
        materialize();
        return *_image;
    }

    void dispose() {
        _image.reset();
        _deferred.reset();
    }

    bool disposed() const { return !_image && !_deferred; }

    int get_width() const { materialize(); return _image->width(); }
    int get_height() const { materialize(); return _image->height(); }
    int get_bpp() const { materialize(); return _bpp; }
    int get_rowlen() const { materialize(); return _image->stride(); }
    std::uint8_t* get_data() const { materialize(); return _image->begin(); }

private:
    void materialize() const {
        if (!_deferred) return;

        std::unique_ptr<image::GnashImage> decoded;
        try {
            decoded = _decodeDeferred ? _decodeDeferred(std::move(_deferred)) :
                image::Input::readImageData(std::move(_deferred), GNASH_FILETYPE_JPEG);
        }
        catch (const ParserException&) {
            // An invalid delayed image must not interrupt the frame that uses it.
        }
        if (decoded) {
            auto* profile = _decodeDeferred ? gnash_deferred_jpeg3 : gnash_deferred_jpeg2;
            ++profile[2];
        }
        else {
            auto empty = std::make_unique<image::ImageRGBA>(1, 1);
            empty->setPixel(0, 0, 0, 0, 0, 0);
            decoded = std::move(empty);
        }
        _bpp = decoded->type() == image::TYPE_RGB ? 24 : 32;
        _image = std::move(decoded);
    }

    mutable std::unique_ptr<image::GnashImage> _image;
    mutable std::unique_ptr<IOChannel> _deferred;
    DeferredDecoder _decodeDeferred = nullptr;
    mutable int _bpp;
""" + text[end:]


def read_members_without_operand_copies(name, text):
    if name.name == "as_value.h":
        return replace_once(text, "    as_object* get_object() const;", """    as_object* get_object() const;
    // Native member lookup can use a live receiver without copying its proxy.
    as_object* getDirectMemberTarget() const;""")
    if name.name == "as_value.cpp":
        return replace_once(text, "void\nas_value::set_undefined()", """as_object* as_value::getDirectMemberTarget() const
{
    if (_type == OBJECT) return getObj();
    if (_type != DISPLAYOBJECT) return nullptr;
    const auto& proxy = boost::get<CharacterProxy>(_value);
    auto* display = proxy.get(true);
    if (!display || display->isDestroyed()) return nullptr;
    return getObject(display);
}

void
as_value::set_undefined()""")

    text = """extern "C" {
volatile unsigned gnash_direct_member_mode = 1;
// Direct object, live display object, other name, other target, guard, numeric names.
volatile unsigned gnash_direct_member_profile[6] = {};
}
""" + text
    return replace_once(text, """ActionGetMember(ActionExec& thread)
{
    as_environment& env = thread.env;

    as_value member_name = env.top(0);""", """ActionGetMember(ActionExec& thread)
{
    as_environment& env = thread.env;

    const auto mode = gnash_direct_member_mode;
    if (mode) {
        bool eligible = env.stack_size() >= 2;
        IF_VERBOSE_ACTION(eligible = false);
        IF_VERBOSE_ASCODING_ERRORS(eligible = false);
        if (eligible) {
            const auto& selector = env.top(0);
            const auto* name = selector.plainString();
            if (name || selector.is_number()) {
                const auto& target = env.top(1);
                auto* object = target.getDirectMemberTarget();
                if (object) {
                    // Resolve the name before user getters can replace either operand.
                    auto& vm = getVM(env);
                    const ObjectURI key = name ? getURI(vm, *name) : getURI(vm, selector.to_string());
                    if (mode == 2) {
                        ++gnash_direct_member_profile[target.get_object() ? 0 : 1];
                        if (!name) ++gnash_direct_member_profile[5];
                    }
                    if (!object->get_member(key, &env.top(1))) env.top(1).set_undefined();
                    env.drop(1);
                    return;
                }
                if (mode == 2) ++gnash_direct_member_profile[3];
            } else if (mode == 2) {
                ++gnash_direct_member_profile[2];
            }
        } else if (mode == 2) {
            ++gnash_direct_member_profile[4];
        }
    }

    as_value member_name = env.top(0);""")


def optimize_plain_variable_reads(name, text):
    if name.name == "string_table.h":
        text = replace_once(text, "\tkey find(const std::string& to_find, bool insert_unfound = true);",
            """\tkey find(const std::string& to_find, bool insert_unfound = true);
    // Return zero when the ordinary variable path parser is required.
    key findPlainVariable(const std::string& name, bool profile);""")
        return replace_once(text, """    struct ShortKey {
        key id = 0;
        unsigned char length = 0;
        char name[shortKeyBytes];
    };
    ShortKey _shortKeys[shortKeyCount] = {};""", """    enum ShortKeySyntax : unsigned char { unclassified, pathless, pathSyntax };
    struct ShortKey {
        key id = 0;
        unsigned char length = 0;
        ShortKeySyntax syntax = unclassified;
        char name[shortKeyBytes];
        bool matches(const std::string& value) const;
    };
    ShortKey& shortKeySlot(const std::string& name);
    ShortKey _shortKeys[shortKeyCount] = {};""")

    if name.name == "string_table.cpp":
        text = 'extern "C" volatile unsigned gnash_plain_variable_profile[5];\n' + text
        text = replace_once(text, """    const auto* bytes = reinterpret_cast<const unsigned char*>(name.data());
    const auto hash = length * 37u + bytes[0] * 17u +
        bytes[length / 2] * 13u + bytes[length - 1] * 7u;
    auto& cached = _shortKeys[hash % shortKeyCount];
    if (cached.id && cached.length == length && !std::memcmp(cached.name, name.data(), length)) {""",
            """    auto& cached = shortKeySlot(name);
    if (cached.matches(name)) {""")
        return replace_once(text, """        cached.id = id;
    }
    return id;
}

string_table::key
string_table::findUncached""", """        cached.id = id;
        cached.syntax = unclassified;
    }
    return id;
}

inline __attribute__((always_inline)) bool string_table::ShortKey::matches(const std::string& value) const
{
    return id && length == value.size() && !std::memcmp(name, value.data(), length);
}

inline __attribute__((always_inline)) string_table::ShortKey& string_table::shortKeySlot(const std::string& name)
{
    const auto length = name.size();
    const auto* bytes = reinterpret_cast<const unsigned char*>(name.data());
    const auto hash = length * 37u + bytes[0] * 17u +
        bytes[length / 2] * 13u + bytes[length - 1] * 7u;
    return _shortKeys[hash % shortKeyCount];
}

string_table::key string_table::findPlainVariable(const std::string& name, bool profile)
{
    const auto length = name.size();
    if (!gnash_short_key_mode || !length || length > shortKeyBytes) {
        if (profile) ++gnash_plain_variable_profile[4];
        return 0;
    }
    auto& cached = shortKeySlot(name);
    const bool matches = cached.matches(name);
    if (matches && cached.syntax == pathless) {
        if (profile) ++gnash_plain_variable_profile[2];
        return cached.id;
    }
    if (matches && cached.syntax == pathSyntax) {
        if (profile) ++gnash_plain_variable_profile[4];
        return 0;
    }
    for (const char ch : name) {
        if (ch == ':' || ch == '.' || ch == '/') {
            if (matches) cached.syntax = pathSyntax;
            if (profile) ++gnash_plain_variable_profile[4];
            return 0;
        }
    }

    const auto id = matches ? cached.id : findUncached(name, true);
    if (!matches && id) {
        std::memcpy(cached.name, name.data(), length);
        cached.length = static_cast<unsigned char>(length);
        cached.id = id;
    }
    if (id) cached.syntax = pathless;
    if (profile) ++gnash_plain_variable_profile[3];
    return id;
}

string_table::key
string_table::findUncached""")

    if name.name == "as_value.h":
        return replace_once(text, """    bool is_string() const {
        return _type == STRING;
    }""", """    bool is_string() const {
        return _type == STRING;
    }

    const std::string* plainString() const { return is_string() ? &getStr() : nullptr; }""")

    if name.name == "as_environment.h":
        return replace_once(text, """as_value getVariable(const as_environment& ctx, const std::string& varname,
    const as_environment::ScopeStack& scope, as_object** retTarget = nullptr);""", """as_value getVariable(const as_environment& ctx, const std::string& varname,
    const as_environment::ScopeStack& scope, as_object** retTarget = nullptr);
bool readPlainVariable(const as_environment& ctx, const as_value& name,
    const as_environment::ScopeStack& scope, as_value& result, bool profile);""")

    if name.name == "ASHandlers.cpp":
        text = 'extern "C" volatile unsigned gnash_plain_variable_mode;\n' + text
        start = text.index("\nActionGetVariable(ActionExec& thread)\n{")
        end = text.index("\nvoid\nActionSetVariable", start)
        section = text[start:end]
        check = section.index("    if (env.get_version() < 5 && top_value.is_sprite()) {")
        after = section.index("\n\n    IF_VERBOSE_ACTION", check)
        validation = "\n".join("    " + line for line in section[check:after].splitlines())
        section = section[:check] + "    checkResult();" + section[after:]
        section = replace_once(section, "    const std::string& var_string = top_value.to_string();", f"""    const auto checkResult = [&] {{
{validation}
    }};
    const auto mode = gnash_plain_variable_mode;
    if (mode) {{
        bool usePlainName = true;
        IF_VERBOSE_ACTION(usePlainName = false);
        if (usePlainName && readPlainVariable(env, top_value, thread.getScopeStack(), top_value, mode == 2)) {{
            checkResult();
            return;
        }}
    }}
    const std::string& var_string = top_value.to_string();""")
        return text[:start] + section + text[end:]

    text = """extern "C" {
volatile unsigned gnash_plain_variable_mode = 1;
volatile unsigned gnash_plain_variable_profile[5] = {};
}
""" + text
    text = replace_once(text, "    void setVariableRaw(const as_environment& env, const std::string& varname,",
        """    as_value readRawVariableKey(const as_environment& env, const ObjectURI& key,
        const std::string* varname, const as_environment::ScopeStack& scope,
        as_object** retTarget, int swfVersion);

    void setVariableRaw(const as_environment& env, const std::string& varname,""")
    text = replace_once(text,
        "as_value\ngetVariable(const as_environment& env, const std::string& varname,",
        """bool readPlainVariable(const as_environment& env, const as_value& name,
    const as_environment::ScopeStack& scope, as_value& result, bool profile)
{
    const auto* spelling = name.plainString();
    auto& vm = env.getVM();
    const auto version = vm.getSWFVersion();
    if (!spelling || version < 6) {
        if (profile) ++gnash_plain_variable_profile[1];
        return false;
    }
    const auto id = vm.getStringTable().findPlainVariable(*spelling, profile);
    if (!id) return false;
    // The operand may be changed by a getter. Only the value of the interned
    // key is used from this point on, with the usual live scope resolution.
    const ObjectURI key(static_cast<NSV::NamedStrings>(id));
    result = readRawVariableKey(env, key, nullptr, scope, nullptr, version);
    if (profile) ++gnash_plain_variable_profile[0];
    return true;
}

as_value
getVariable(const as_environment& env, const std::string& varname,""")
    text = replace_once(text, """    as_value val;

    VM& vm = env.getVM();
    const int swfVersion = vm.getSWFVersion();
    const ObjectURI& key = getURI(vm, varname);

    // Check the scope stack.""", """    VM& vm = env.getVM();
    const int swfVersion = vm.getSWFVersion();
    const ObjectURI key = getURI(vm, varname);
    return readRawVariableKey(env, key, &varname, scope, retTarget, swfVersion);
}

as_value readRawVariableKey(const as_environment& env, const ObjectURI& key,
    const std::string* varname, const as_environment::ScopeStack& scope,
    as_object** retTarget, int swfVersion)
{
    as_value val;
    VM& vm = env.getVM();
    // Check the scope stack.""")
    text = replace_once(text, "       if (findLocal(vm.currentCall().locals(), varname, val, retTarget)) {",
        """       assert(varname);
       if (findLocal(vm.currentCall().locals(), *varname, val, retTarget)) {""")
    text = replace_once(text, 'log_debug("Took %s as _global, returning _global", varname);',
        'log_debug("Took %s as _global, returning _global", varname ? *varname : toString(vm, key));')
    text = replace_once(text, 'log_debug("Found %s in _global", varname);',
        'log_debug("Found %s in _global", varname ? *varname : toString(vm, key));')
    return replace_once(text, 'log_aserror(_("reference to non-existent variable \'%s\'"), varname);',
        'log_aserror(_("reference to non-existent variable \'%s\'"), varname ? *varname : toString(vm, key));')


def gnash_source(path, data):
    name = PurePosixPath(path)
    if name.suffix not in (".h", ".hpp", ".cpp"):
        return data
    text = data.decode("utf-8", errors="surrogateescape")
    if any(needle in text for needle in THREAD_TYPES):
        for before, after in THREAD_TYPES.items():
            text = text.replace(before, after)
        text = '#include "h1_threading.h"\n' + text
    if name.as_posix() in ("libbase/string_table.h", "libbase/string_table.cpp"):
        text = cache_case_keys(name, text)
    if name.as_posix() in ("libbase/string_table.h", "libbase/string_table.cpp", "libcore/as_value.h",
                          "libcore/as_environment.h", "libcore/as_environment.cpp", "libcore/vm/ASHandlers.cpp"):
        text = optimize_plain_variable_reads(name, text)
    if name.as_posix() in ("libcore/as_value.h", "libcore/as_value.cpp", "libcore/vm/ASHandlers.cpp"):
        text = read_members_without_operand_copies(name, text)
    if name.as_posix() in ("libcore/swf/DefineBitsTag.cpp", "librender/agg/Renderer_agg_bitmap.h"):
        text = defer_jpegs(name, text)
    if name.as_posix() in ("libcore/swf/DefineShapeTag.h", "libcore/swf/DefineShapeTag.cpp",
                          "libcore/parser/SWFMovieDefinition.h", "libcore/parser/SWFMovieDefinition.cpp", "libcore/Shape.h"):
        text = defer_shapes(name, text)
    if name.as_posix() in ("libcore/swf/DefineFontTag.h", "libcore/swf/DefineFontTag.cpp", "libcore/Font.cpp"):
        text = defer_font_glyphs(name, text)
    if name.as_posix() == "libcore/swf/PlaceObject2Tag.cpp":
        text = compact_ratio_moves(text)
    if name.as_posix() in ("libcore/swf/PlaceObject2Tag.h", "libcore/swf/PlaceObject2Tag.cpp"):
        text = pack_optional_place_data(name, text)
    if name.as_posix() in ("libcore/parser/movie_definition.h", "libcore/parser/sprite_definition.h",
                          "libcore/parser/sprite_definition.cpp", "libcore/parser/SWFMovieDefinition.h",
                          "libcore/MovieClip.cpp"):
        text = pack_sprite_timelines(name, text)
    if name.as_posix() in ("libcore/parser/sprite_definition.h", "libcore/parser/sprite_definition.cpp"):
        text = defer_sprite_timelines(name, text)
    if name.as_posix() in ("libsound/LiveSound.h", "libsound/LiveSound.cpp", "libsound/EmbedSoundInst.h",
                          "libsound/EmbedSoundInst.cpp"):
        text = bound_long_mp3_pcm(name, text)
    if name.as_posix() in ("libbase/zlib_adapter.h", "libbase/zlib_adapter.cpp", "libcore/SWFStream.h",
                          "libcore/swf/tag_loaders.cpp", "libsound/sound_handler.h", "libsound/sound_handler.cpp",
                          "libsound/EmbedSound.h", "libsound/EmbedSound.cpp", "libsound/EmbedSoundInst.h",
                          "libsound/EmbedSoundInst.cpp"):
        text = stream_large_mp3(name, text)
    if name.as_posix() in ("libbase/zlib_adapter.h", "libbase/zlib_adapter.cpp",
                          "libcore/swf/DefineShapeTag.cpp", "libcore/swf/tag_loaders.cpp",
                          "libsound/sound_handler.h", "libsound/sound_handler.cpp",
                          "libsound/EmbedSound.h", "libsound/EmbedSound.cpp", "libsound/EmbedSoundInst.cpp"):
        text = share_cws_asset_checkpoints(name, text)
    if name.as_posix() == "libbase/GnashImageJpeg.h":
        text = '#include "jpeg_ipu.h"\n' + text
        text = replace_once(text, "    bool _compressorOpened;", """    bool _compressorOpened;
    std::unique_ptr<h1::JpegPlaneReader> _planar;
    std::uint32_t _jpegStarted = 0;""")
    if name.as_posix() == "libbase/GnashImageJpeg.cpp":
        text = '#include "raster_profile.h"\n' + text
        text = replace_once(text, """    assert(!_compressorOpened);

    if (setjmp(_jmpBuf)) {""", """    assert(!_compressorOpened);
    _planar.reset();
    _jpegStarted = h1::rasterTicks();

    if (setjmp(_jmpBuf)) {""")
        text = replace_once(text, "    jpeg_start_decompress(&m_cinfo);", """    _planar = h1::JpegPlaneReader::prepare(m_cinfo);
    jpeg_start_decompress(&m_cinfo);
    ++gnash_jpeg_profile[0];
    if (_planar) ++gnash_jpeg_profile[1];""")
        text = replace_once(text, "        jpeg_finish_decompress(&m_cinfo);", """        jpeg_finish_decompress(&m_cinfo);
        _planar.reset();""")
        text = replace_once(text, """    assert(_compressorOpened);
    assert(m_cinfo.output_scanline < m_cinfo.output_height);""", """    assert(_compressorOpened);
    if (setjmp(_jmpBuf)) throw ParserException("Invalid JPEG image data");
    if (_planar) {
        if (!_planar->read(m_cinfo, rgb_data)) throw ParserException("Could not read JPEG planes");
        if (_planar->finished()) gnash_jpeg_profile[6] += h1::rasterTicks() - _jpegStarted;
        return;
    }
    assert(m_cinfo.output_scanline < m_cinfo.output_height);""")
        text = replace_once(text, """    // Expand grayscale to RGB""", """    if (m_cinfo.output_scanline == m_cinfo.output_height)
        gnash_jpeg_profile[6] += h1::rasterTicks() - _jpegStarted;

    // Expand grayscale to RGB""")
    if name.as_posix() in ("libcore/movie_root.h", "libcore/movie_root.cpp", "libcore/DisplayObject.h",
                          "libcore/DisplayObject.cpp", "libcore/MovieClip.cpp"):
        text = optimize_display_name_lookup(name, text)
    if name.as_posix() in ("libcore/movie_root.h", "libcore/movie_root.cpp"):
        text = update_timeline(name, text)
    if name.as_posix() == "libcore/movie_root.cpp":
        # Audio consumes its own PCM queue. Movie deadlines always use the H1 clock.
        start = text.index("#ifdef USE_SOUND", text.index("movie_root::advance()"))
        clock = text.index("            // Driven by frame rate", start)
        end = text.index("        // Always do this.", clock)
        text = text[:start] + """        if (_movieTimeline.take(now, gnash_minimum_logic_spacing != 0,
                                 &gnash_discarded_frame_deadlines)) {
            advanced = true;
            advanceMovie();
        }

""" + text[end:]
        text = profile_movie_advance(text)
        text = snapshot_key_listeners(text)
        text = """#include "audio.h"
#include <cstdint>
extern "C" {
extern volatile std::uint32_t gnash_minimum_logic_spacing;
extern volatile std::uint32_t gnash_discarded_frame_deadlines;
}
""" + text
        queued_action = "        code->execute();"
        text = replace_once(text, queued_action, queued_action + "\n        h1::serviceAudioDuringWork();")
    if name.as_posix() == "libcore/MovieClip.cpp":
        text = """#include "audio.h"
#include "raster_profile.h"
extern "C" {
extern bool gnash_trace_root_rewind;
extern volatile std::uint32_t gnash_root_rewind_profile[3];
extern volatile std::uint32_t gnash_trace_slow_frame;
extern std::uint32_t gnash_frame_nested_rewinds[3];
}
""" + text
        text = replace_once(text, """    DisplayList tmplist;
    for (size_t f = 0; f < tgtFrame; ++f) {""", """    const bool traceRoot = gnash_trace_root_rewind && this == get_root();
    const bool traceNested = gnash_trace_slow_frame && this != get_root();
    const auto started = traceRoot || traceNested ? h1::rasterTicks() : 0;
    DisplayList tmplist;
    for (size_t f = 0; f < tgtFrame; ++f) {""")
        replay_frame = "        executeFrameTags(f, tmplist, SWF::ControlTag::TAG_DLIST);"
        text = replace_once(text, replay_frame, replay_frame + """
        if ((f & 31u) == 31u) h1::serviceAudioDuringWork();""")
        skip_frame = """            executeFrameTags(_currentFrame, _displayList,
                    SWF::ControlTag::TAG_DLIST);"""
        text = replace_once(text, skip_frame, skip_frame + """
            if ((_currentFrame & 31u) == 31u) h1::serviceAudioDuringWork();""")
        text = replace_once(text, """    _displayList.mergeDisplayList(tmplist, *this);""",
            """    const auto replayed = traceRoot || traceNested ? h1::rasterTicks() : 0;
    _displayList.mergeDisplayList(tmplist, *this);
    if (traceRoot) {
        ++gnash_root_rewind_profile[0];
        gnash_root_rewind_profile[1] += replayed - started;
        gnash_root_rewind_profile[2] += h1::rasterTicks() - replayed;
    } else if (traceNested) {
        ++gnash_frame_nested_rewinds[0];
        gnash_frame_nested_rewinds[1] += replayed - started;
        gnash_frame_nested_rewinds[2] += h1::rasterTicks() - replayed;
    }""")
    if name.as_posix() in ("libcore/MovieClip.cpp", "libcore/MovieClip.h", "libcore/DisplayList.h",
                          "libcore/swf/RemoveObjectTag.cpp"):
        text = local_rewind_damage(name, text)
    if name.as_posix() in ("libcore/movie_root.h", "libcore/movie_root.cpp", "libcore/MovieClip.cpp"):
        text = inline_frame_events(name, text)
    if name.as_posix() == "libcore/DisplayObject.cpp":
        text = optimize_display_object_names(text)
        text = """extern "C" {
extern volatile unsigned gnash_trace_slow_frame;
extern unsigned gnash_frame_action_depth;
extern unsigned gnash_frame_invalidation_peak[8];
extern bool gnash_had_dynamic_mask;
}
""" + text
        text = replace_once(text, "void\nDisplayObject::setMask(DisplayObject* mask)\n{",
            "void\nDisplayObject::setMask(DisplayObject* mask)\n{\n    if (mask) gnash_had_dynamic_mask = true;")
        capture_bounds = "        add_invalidated_bounds(m_old_invalidated_ranges, true);"
        text = replace_once(text, capture_bounds, capture_bounds + """
        if (gnash_trace_slow_frame) {
            const auto bounds = m_old_invalidated_ranges.getFullArea();
            if (bounds.isFinite()) {
                const auto width = std::int64_t(bounds.getMaxX()) - bounds.getMinX();
                const auto height = std::int64_t(bounds.getMaxY()) - bounds.getMinY();
                // Record large old bounds without multiplying unbounded SWF coordinates.
                if (width >= 5000 && height >= 2500) {
                    const auto area = static_cast<unsigned>(std::min<std::int64_t>(width, 16000) *
                        std::min<std::int64_t>(height, 12000));
                    auto& peak = gnash_frame_invalidation_peak;
                    if (area > peak[0]) {
                        peak[0] = area;
                        peak[1] = reinterpret_cast<std::uintptr_t>(__builtin_return_address(0));
                        peak[2] = static_cast<unsigned>(get_depth());
                        peak[3] = gnash_frame_action_depth;
                        peak[4] = static_cast<unsigned>(bounds.getMinX());
                        peak[5] = static_cast<unsigned>(bounds.getMinY());
                        peak[6] = static_cast<unsigned>(bounds.getMaxX());
                        peak[7] = static_cast<unsigned>(bounds.getMaxY());
                    }
                }
            }
        }""")
    if name.as_posix() in ("libcore/SWFMovie.cpp", "libcore/SWFMovie.h"):
        text = pack_movie_characters(name, text)
    if name.as_posix() in ("libcore/PropertyList.cpp", "libcore/PropertyList.h"):
        text = cache_property_lookup(name, text)
    if name.as_posix() == "libcore/as_value.cpp":
        text = """#include <cstdint>
extern "C" {
// 0 bypasses direct integer formatting; 2 also counts eligible values.
volatile std::uint32_t gnash_integer_decimal_mode = 1;
volatile std::uint32_t gnash_integer_decimal_profile[2] = {};
}
""" + text
        text = replace_once(text, """    std::ostringstream ostr;

    if (radix == 10) {""", """    if (radix == 10) {
        const auto mode = gnash_integer_decimal_mode;
        if (mode == 2) ++gnash_integer_decimal_profile[0];
        // Every int32 decimal spelling fits the existing 15-digit precision.
        if (mode && val >= -2147483648.0 && val <= 2147483647.0) {
            const auto value = static_cast<std::int32_t>(val);
            if (static_cast<double>(value) == val) {
                if (mode == 2) ++gnash_integer_decimal_profile[1];
                auto magnitude = static_cast<std::uint32_t>(value);
                if (value < 0) magnitude = 0u - magnitude;
                char buffer[11];
                char* const end = buffer + sizeof(buffer);
                char* digits = end;
                do {
                    const auto quotient = magnitude / 10u;
                    *--digits = static_cast<char>('0' + magnitude - 10u * quotient);
                    magnitude = quotient;
                } while (magnitude);
                if (value < 0) *--digits = '-';
                return std::string(digits, end);
            }
        }
    }

    std::ostringstream ostr;

    if (radix == 10) {""")
    if name.as_posix() == "libcore/as_object.cpp":
        text = replace_once(text, """        _uri(uri),
        _iterations(0),
        _condition(std::move(cmp))
    {
        _visited.insert(top);
    }""", """        _uri(uri),
        _visited{top},
        _iterations(0),
        _condition(std::move(cmp))
    {}""")
        text = replace_once(text, """        // TODO: there is recursion prevention anyway; is this extra 
        // check for circularity really necessary?
        if (!_visited.insert(_object).second) return 0;
        return _object && !_object->displayObject();""", """        if (!_object || _object->displayObject()) return false;

        // Own-property hits and shallow prototype chains need no heap nodes.
        for (size_t i = 0; i < _iterations && i < inlinePrototypeCount; ++i) {
            if (_visited[i] == _object) return false;
        }
        if (_iterations < inlinePrototypeCount) {
            _visited[_iterations] = _object;
            return true;
        }
        return _additionalVisited.insert(_object).second;""")
        text = replace_once(text, "    std::set<const as_object*> _visited;", """    static constexpr size_t inlinePrototypeCount = 8;
    const as_object* _visited[inlinePrototypeCount];
    std::set<const as_object*> _additionalVisited;""")
    if name.as_posix() in ("libcore/Property.h", "libcore/as_object.cpp"):
        text = simplify_property_reads(name, text)
    if name.as_posix() in ("libcore/PropertyList.h", "libcore/PropertyList.cpp", "libcore/as_object.h",
                          "libcore/as_object.cpp", "libcore/MovieClip.cpp"):
        text = specialize_enter_frame_dispatch(name, text)
    if name.as_posix() in ("libcore/PropertyList.h", "libcore/PropertyList.cpp", "libcore/Property.h", "libcore/Property.cpp",
                          "libcore/as_object.cpp"):
        text = cache_missing_enter_frame(name, text)
    if name.as_posix() == "libcore/as_environment.cpp":
        text = replace_once(text, "        subpart = p;\n", "")
        text = replace_once(text, """            // Cut off the slash and everything after it.
            subpart.resize(next_slash - p);
        }""", """            subpart.assign(p, next_slash - p);
        } else {
            subpart = p;
        }""")
        start = text.index("    const size_t lastDotOrColon = var_path_in.find_last_of")
        end = text.index("    return true;", start)
        text = text[:start] + """    // Scan directly to avoid a character-set lookup for every byte.
    size_t separator = var_path_in.size();
    while (separator) {
        const char ch = var_path_in[--separator];
        if (ch == ':' || ch == '.') break;
    }
    if (!separator) return false;

    // The path may apparently not end with more than one colon.
    if (separator > 1 && var_path_in[separator - 2] == ':' &&
            var_path_in[separator - 1] == ':') return false;

    if (&path == &var_path_in) {
        std::string member(var_path_in, separator + 1);
        path.resize(separator);
        var = std::move(member);
    } else {
        path.assign(var_path_in, 0, separator);
        var.assign(var_path_in, separator + 1, std::string::npos);
    }

#ifdef DEBUG_TARGET_FINDING
    log_debug("path: %s, var: %s", path, var);
#endif

""" + text[end:]
    if name.as_posix() == "libcore/vm/ActionExec.cpp":
        text = """#include "audio.h"
#include "raster_profile.h"
extern "C" {
extern bool gnash_trace_actions;
extern volatile std::uint32_t gnash_trace_slow_frame;
extern std::uint32_t gnash_frame_action_depth;
extern std::uint32_t gnash_frame_action_peak[7];
extern std::uint32_t gnash_frame_action_totals[2];
// Calls, total ticks, maximum ticks, bytecode offset and size, first 16 bytes.
volatile std::uint32_t gnash_op_profile[256][9] = {};
volatile std::uint32_t gnash_action_audio_checkpoints = 0;
}
""" + text
        text = replace_once(text, "void\nActionExec::operator()()", """namespace {

// H1 drives AVM1 and PCM cooperatively. Share the budget across nested
// action blocks so long straight-line scripts and short nested calls both
// service the PCM queue without changing action order.
constexpr unsigned audioCheckpointActions = 128;
unsigned actionsUntilAudioCheckpoint = audioCheckpointActions;

// Nested action calls are already included in the outer block's elapsed time.
class FrameActionTimer {
public:
    FrameActionTimer(const action_buffer& code, std::size_t pc)
        : code_(code), pc_(pc), measured_(gnash_trace_slow_frame != 0),
          started_(measured_ && ++gnash_frame_action_depth == 1 ? h1::rasterTicks() : 0)
    {}

    ~FrameActionTimer()
    {
        if (!measured_ || --gnash_frame_action_depth) return;
        const auto elapsed = h1::rasterTicks() - started_;
        ++gnash_frame_action_totals[0];
        gnash_frame_action_totals[1] += elapsed;
        auto& peak = gnash_frame_action_peak;
        if (elapsed <= peak[0]) return;
        peak[0] = elapsed;
        peak[1] = pc_;
        peak[2] = code_.size();
        for (unsigned word = 0; word < 4; ++word) {
            std::uint32_t prefix = 0;
            for (unsigned byte = 0; byte < 4 && word * 4 + byte < code_.size(); ++byte) {
                prefix |= std::uint32_t(code_[word * 4 + byte]) << (byte * 8);
            }
            peak[3 + word] = prefix;
        }
    }

private:
    const action_buffer& code_;
    const std::size_t pc_;
    const bool measured_;
    const std::uint32_t started_;
};

} // anonymous namespace

void
ActionExec::operator()()""")
        text = replace_once(text, "    if (vm.getRoot().scriptsDisabled()) return;",
            "    if (vm.getRoot().scriptsDisabled()) return;\n    FrameActionTimer frameTimer(code, pc);")
        script_clock = "    SystemClock clock; // TODO: should we use a CPUClock here ?"
        text = replace_once(text, script_clock, script_clock + "\n    unsigned backBranches = 0;")
        branch_back = "            if (next_pc <= pc) {"
        text = replace_once(text, branch_back, branch_back +
            "\n                if ((++backBranches & 15u) == 0) h1::serviceAudioDuringWork();")
        execute = "            ash.execute(static_cast<SWF::ActionType>(action_id), *this);"
        text = replace_once(text, execute, """            if (!--actionsUntilAudioCheckpoint) {
                actionsUntilAudioCheckpoint = audioCheckpointActions;
                ++gnash_action_audio_checkpoints;
                h1::serviceAudioDuringWork();
            }

            if (gnash_trace_actions) {
                const auto start = h1::rasterTicks();
                ash.execute(static_cast<SWF::ActionType>(action_id), *this);
                const auto elapsed = h1::rasterTicks() - start;
                auto& sample = gnash_op_profile[action_id];
                ++sample[0];
                sample[1] += elapsed;
                if (elapsed > sample[2]) {
                    sample[2] = elapsed;
                    sample[3] = pc;
                    sample[4] = code.size();
                    for (unsigned word = 0; word < 4; ++word) {
                        std::uint32_t bytes = 0;
                        for (unsigned i = 0; i < 4 && word * 4 + i < code.size(); ++i)
                            bytes |= std::uint32_t(code[word * 4 + i]) << (i * 8);
                        sample[5 + word] = bytes;
                    }
                }
            } else {
                ash.execute(static_cast<SWF::ActionType>(action_id), *this);
            }""")
    if name.as_posix() == "libsound/sound_handler.h":
        text = replace_once(text, "protected:\n\n    sound_handler(media::MediaHandler* m)", """protected:

    // A native caller can provide independent scratch space for nSamples samples.
    void fetchSamplesUsingScratch(std::int16_t* to, unsigned int nSamples, std::int16_t* scratch);

    sound_handler(media::MediaHandler* m)""")
        text = replace_once(text, "    InputStreams _inputStreams;", """    InputStreams _inputStreams;
    std::unique_ptr<std::int16_t[]> _h1MixScratch;
    unsigned int _h1MixCapacity = 0;""")
    if name.as_posix() == "libsound/sound_handler.cpp":
        text = """#include <cstdint>
extern "C" {
extern bool gnash_reuse_mix_scratch;
extern volatile std::uint32_t gnash_mix_scratch_profile[3];
extern volatile std::uint32_t gnash_fixed_mix_scratch_calls;
}
""" + text
        text = replace_once(text, "sound_handler::fetchSamples(std::int16_t* to, unsigned int nSamples)\n{",
            """sound_handler::fetchSamples(std::int16_t* to, unsigned int nSamples)
{
    fetchSamplesUsingScratch(to, nSamples, nullptr);
}

void
sound_handler::fetchSamplesUsingScratch(std::int16_t* to, unsigned int nSamples, std::int16_t* scratch)
{""")
        text = replace_once(text, """        // A buffer to fetch InputStream samples into
        std::unique_ptr<std::int16_t[]> buf(new std::int16_t[nSamples]);""", """        // The H1 mixer runs on the playback thread. Each stream initializes
        // the prefix it reports, so its scratch can be reused across calls.
        std::unique_ptr<std::int16_t[]> temporary;
        const bool reuse = gnash_reuse_mix_scratch;
        std::int16_t* buf;
        if (reuse && scratch) {
            buf = scratch;
            ++gnash_fixed_mix_scratch_calls;
            ++gnash_mix_scratch_profile[1];
        } else if (reuse) {
            if (nSamples > _h1MixCapacity) {
                _h1MixScratch.reset(new std::int16_t[nSamples]);
                _h1MixCapacity = nSamples;
                ++gnash_mix_scratch_profile[0];
            } else {
                ++gnash_mix_scratch_profile[1];
            }
            buf = _h1MixScratch.get();
        } else {
            temporary.reset(new std::int16_t[nSamples]);
            buf = temporary.get();
            ++gnash_mix_scratch_profile[0];
        }""")
        text = replace_once(text, """            unsigned int wrote = is->fetchSamples(buf.get(), nSamples);
            if (wrote < nSamples) {
                // fill what wasn't written
                std::fill(buf.get()+wrote, buf.get()+nSamples, 0);
            }""", """            const unsigned int wrote = is->fetchSamples(buf, nSamples);
            const unsigned int mixSamples = reuse ? std::min(wrote, nSamples) : nSamples;
            if (wrote < nSamples) {
                if (reuse) gnash_mix_scratch_profile[2] += nSamples - wrote;
                else std::fill(buf + wrote, buf + nSamples, 0);
            }""")
        text = replace_once(text, "            mix(to, buf.get(), nSamples, finalVolumeFact);",
                            "            if (mixSamples) mix(to, buf, mixSamples, finalVolumeFact);")
    if name.as_posix() == "libsound/StreamingSound.cpp":
        text = replace_once(text, "if (consumed == block.size())", "if (consumed == inputSize)")
    if name.as_posix() == "libbase/SimpleBuffer.h":
        text = replace_once(text, """\t\t_capacity = std::max(newCapacity, _capacity*2);

\t\tstd::unique_ptr<std::uint8_t[]> tmp;
\t\ttmp.swap(_data);
\t\t
\t\t_data.reset(new std::uint8_t[_capacity]);

\t\tif ( tmp.get() )
\t\t{
\t\t\tif ( _size ) std::copy(tmp.get(), tmp.get()+_size, _data.get());
\t\t}""", """        const auto capacity = std::max(newCapacity, _capacity * 2);
        std::unique_ptr<std::uint8_t[]> resized(new std::uint8_t[capacity]);
        if (_size) std::copy_n(_data.get(), _size, resized.get());
        _data.swap(resized);
        _capacity = capacity;""")
    if name.as_posix() == "libbase/GC.cpp":
        text = profile_collection(text)
    if name.as_posix() == "libcore/parser/SWFParser.cpp":
        text = replace_once(text, "namespace gnash {", """void gnashH1ReportSwfProgress(const gnash::movie_definition*, std::size_t);

namespace gnash {""")
        text = replace_once(text, "#include <iomanip>", """#include <iomanip>
#include <new>

extern "C" {
// Number of recorded contexts, then tag, stream position, end and completed frames.
volatile std::uint32_t gnash_swf_oom_tag[9] = {};
}""")
        text = replace_once(text, "        catch (const ParserException& e) {", """        catch (const std::bad_alloc&) {
            // Nested sprite parsers report the inner tag before its container.
            const auto count = gnash_swf_oom_tag[0];
            if (count < 2) {
                auto* info = gnash_swf_oom_tag + 1 + count * 4;
                info[0] = _tag;
                info[1] = _stream.tell();
                info[2] = _stream.get_tag_end_position();
                info[3] = _md->get_loading_frame();
                gnash_swf_oom_tag[0] = count + 1;
            }
            throw;
        }
        catch (const ParserException& e) {""")
        text = replace_once(text, "        _bytesRead += (_stream.tell() - startPos);", """        const auto position = _stream.tell();
        _bytesRead += position - startPos;
        gnashH1ReportSwfProgress(_md, position);""")
    if name.as_posix() in ("libcore/parser/SWFParser.h", "libcore/parser/SWFParser.cpp",
                          "libcore/parser/SWFMovieDefinition.h", "libcore/parser/SWFMovieDefinition.cpp",
                          "libcore/MovieClip.cpp"):
        text = resume_swf_loading(name, text)
    if name.as_posix() == "libbase/StreamProvider.cpp":
        # Decode only characters that the H1 picker escapes in local URLs.
        # Separators and parent components must still go through URL normalization.
        text = replace_once(text, "struct dummy : public IOChannel", """static std::string pickerFilePath(const std::string& path)
{
    std::string result;
    result.reserve(path.size());
    for (std::size_t i = 0; i < path.size(); ++i) {
        if (path.compare(i, 3, "%23") == 0) {
            result += '#';
            i += 2;
        } else if (path.compare(i, 3, "%25") == 0) {
            result += '%';
            i += 2;
        } else {
            result += path[i];
        }
    }
    return result;
}

struct dummy : public IOChannel""")
        native_open = 'FILE *newin = std::fopen(path.c_str(), "rb");'
        if text.count(native_open) != 2:
            raise ValueError("Unexpected Gnash local file entry points")
        text = text.replace(native_open, r"""if (path.find('\\') != std::string::npos) return stream;
            FILE *newin = std::fopen(pickerFilePath(path).c_str(), "rb");""")
    if name.as_posix() == "libcore/asobj/SharedObject_as.cpp":
        text = use_sidecar_saves(text)
    if name.as_posix() == "librender/agg/Renderer_agg.h":
        entry = "    virtual unsigned int getBytesPerPixel() const = 0;"
        text = replace_once(text, entry, entry + "\n\n" +
            "    virtual const std::vector<geometry::Range2d<int>>& outputClips() const = 0;")
    if name.as_posix() == "librender/agg/Renderer_agg.cpp":
        entry = "  virtual unsigned int getBytesPerPixel() const {"
        text = replace_once(text, entry, """  const ClipBounds& outputClips() const override {
    return _clipbounds;
  }

""" + entry)
        text = reuse_fill_buffers(cache_projections(use_prepared_paths(profile_renderer(update_raster(text)))))
        text = defer_rounded_strokes(enable_fast_strokes(
            reuse_mask_surfaces(reuse_stroke_workspace(cache_fill_coverage(text)))))
        text = draw_device_glyphs(accelerate_mask_spans(fast_fill_curves(text)))
        text = paint_bitmap_rectangles(text)
        assert text.count("StyleHandler sh;") == 2
        text = text.replace("StyleHandler sh;", "StyleHandler sh(_gradientTables);")
        text = draw_direct_bitmap_shapes(name, text)
        text = replace_once(text, "    h1::FillCoverageCache _fillCoverage;",
            "    GradientTables _gradientTables;\n    h1::FillCoverageCache _fillCoverage;")
        text = '#include "audio.h"\n' + text
        text = replace_once(text, "      for (size_t i = 0; i < pcount; ++i) {",
            "      for (size_t i = 0; i < pcount; ++i) {\n"
            "        if ((i & 63u) == 63) h1::serviceAudioDuringEdges();")
        text = replace_once(text, """            for (const Edge& edge : this_path_gnash.m_edges) {
                rasc.line_to(fillSubpixel(edge.ap.x), fillSubpixel(edge.ap.y));""",
            """            unsigned edgeCount = 0;
            for (const Edge& edge : this_path_gnash.m_edges) {
                if ((++edgeCount & 63u) == 0) h1::serviceAudioDuringEdges();
                rasc.line_to(fillSubpixel(edge.ap.x), fillSubpixel(edge.ap.y));""")
        shape_entry = """    void drawShape(const SWF::ShapeRecord& shape, const Transform& xform)
    {"""
        text = replace_once(text, shape_entry, shape_entry + "\n        h1::serviceAudioDuringWork();")
        glyph_entry = "    if (shape.subshapes().empty()) return;"
        text = replace_once(text, glyph_entry, "    h1::serviceAudioDuringWork();\n" + glyph_entry)
        text = stream_renderer_paths(text)
        text = cache_exact_fill_curves(text)
        text = read_projected_curves(text)
        text = simplify_large_grayscale_tiling(name, text)
        text = cache_large_fill_coverage(text)
    if name.as_posix() == "librender/agg/Renderer_agg_style.h":
        text = reuse_gradient_luts(optimize_constant_gradient_rows(defer_fill_inversions(text)))
        text = sample_horizontal_bitmap_fills(text)
        text = draw_direct_bitmap_shapes(name, text)
        text = simplify_large_grayscale_tiling(name, text)
    if name.as_posix() in ("libcore/swf/ShapeRecord.h", "libcore/swf/ShapeRecord.cpp"):
        text = prepare_vector_paths(name, text)
    if name.as_posix() in ("libcore/SWFMatrix.cpp", "libcore/SWFRect.cpp"):
        text = transform_axis_aligned_bounds(name, text)
    if name.as_posix() == "libcore/SWFMatrix.cpp":
        text = reuse_axis_matrix_inverses(text)
        text = decompose_axis_matrix(text)
    if name.as_posix() == "libcore/DisplayObject.cpp":
        text = '#include "raster_profile.h"\n' + text
        text = replace_once(text, """    SWFRect mybounds = getBounds();
    getWorldMatrix(*this).transform(mybounds);""", """    h1::RasterTimer timer(h1::display_bounds);
    SWFRect mybounds = getBounds();
    getWorldMatrix(*this).transform(mybounds);""")
    if name.as_posix() == "libcore/Geometry.h":
        text = replace_once(text, """        mat.transform(ap);
        mat.transform(cp);""", """        const bool isLine = straight();
        mat.transform(ap);
        if (isLine) cp = ap;
        else mat.transform(cp);""")
    if name.as_posix() == "libcore/DisplayList.cpp":
        text = local_rewind_damage(name, skip_equivalent_shape(text))
    if name.as_posix() in ("libcore/StaticText.h", "libcore/DisplayList.h",
            "libcore/DisplayList.cpp", "libcore/MovieClip.cpp"):
        text = localize_nested_rewind_damage(name, text)
    if name.as_posix() == "libcore/Shape.h":
        text = replace_once(text, "    virtual bool pointInShape", """    bool hasSameDefinition(const Shape& other) const {
        return _def == other._def;
    }

    virtual bool pointInShape""")
    if name.as_posix() in ("librender/Renderer.h", "librender/agg/Renderer_agg.cpp",
            "libcore/swf/DefineShapeTag.h", "libcore/Shape.h", "libcore/Shape.cpp",
            "libcore/DisplayObject.h", "libcore/DisplayObject.cpp", "libcore/DisplayList.h",
            "libcore/DisplayList.cpp", "libcore/MovieClip.cpp"):
        text = omit_opaque_covered_objects(name, text)
    if name.as_posix() in ("librender/Renderer.h", "librender/agg/Renderer_agg.cpp", "libcore/DisplayList.cpp"):
        text = trim_opaque_prefix(name, text)
    if name.as_posix() in ("libcore/DisplayList.h", "libcore/DisplayList.cpp", "libcore/DisplayObject.cpp"):
        text = cache_large_display_names(name, text)
    return text.encode("utf-8", errors="surrogateescape")


def cache_stroke_arc_offsets(text):
    text = replace_once(text, '#include "agg_vertex_sequence.h"',
        '#include "agg_vertex_sequence.h"\n#include "stroke_arc_cache.h"')
    start = text.index('        double a1 = atan2(dy1 * m_width_sign')
    end = text.index('        add_vertex(vc, x + dx2, y + dy2);', start)
    text = text[:start] + """        add_vertex(vc, x + dx1, y + dy1);
        gnash::h1::StrokeArcCache::draw(false, dx1, dy1, dx2, dy2,
            m_width, m_approx_scale, x, y,
            [&](double vx, double vy) { add_vertex(vc, vx, vy); },
            [&](auto offset) {
                double a1 = atan2(dy1 * m_width_sign, dx1 * m_width_sign);
                double a2 = atan2(dy2 * m_width_sign, dx2 * m_width_sign);
                const double max_step = arc_step();
                if (m_width_sign > 0 && a1 > a2) a2 += 2 * pi;
                if (m_width_sign < 0 && a1 < a2) a2 -= 2 * pi;
                const double sweep = a2 - a1;
                const int n = int(fabs(sweep) / max_step);
                const double step = sweep / (n + 1);
                a1 += step;
                for (int i = 0; i < n; ++i) {
                    offset(cos(a1) * m_width, sin(a1) * m_width);
                    a1 += step;
                }
            });
""" + text[end:]
    start = text.index('            double da = arc_step();', text.index('math_stroke<VC>::calc_cap'))
    end = text.index('            add_vertex(vc, v0.x + dx1, v0.y - dy1);', start)
    return text[:start] + """            add_vertex(vc, v0.x - dx1, v0.y + dy1);
            gnash::h1::StrokeArcCache::draw(true, dx1, dy1, 0, 0,
                m_width, m_approx_scale, v0.x, v0.y,
                [&](double vx, double vy) { add_vertex(vc, vx, vy); },
                [&](auto offset) {
                    const int n = int(pi / arc_step());
                    const double step = pi / (n + 1) * m_width_sign;
                    double angle = m_width_sign > 0 ? atan2(dy1, -dx1) : atan2(-dy1, dx1);
                    angle += step;
                    for (int i = 0; i < n; ++i) {
                        offset(cos(angle) * m_width, sin(angle) * m_width);
                        angle += step;
                    }
                });
""" + text[end:]


def reuse_stroke_normals(path, text):
    if path.name == "agg_math_stroke.h":
        text = replace_once(text, "        void calc_join(VertexConsumer& vc,",
            """        point_d segment_normal(const vertex_dist& a, const vertex_dist& b, double length) const
        {
            return point_d(m_width * (b.y - a.y) / length,
                           m_width * (b.x - a.x) / length);
        }

        void calc_join_with_normals(VertexConsumer& vc, const vertex_dist& v0,
                                    const vertex_dist& v1, const vertex_dist& v2,
                                    double len1, double len2,
                                    const point_d& first, const point_d& second);

        void calc_join(VertexConsumer& vc,""")
        return replace_once(text, """        double dx1 = m_width * (v1.y - v0.y) / len1;
        double dy1 = m_width * (v1.x - v0.x) / len1;
        double dx2 = m_width * (v2.y - v1.y) / len2;
        double dy2 = m_width * (v2.x - v1.x) / len2;""",
            """        const auto first = segment_normal(v0, v1, len1);
        const auto second = segment_normal(v1, v2, len2);
        calc_join_with_normals(vc, v0, v1, v2, len1, len2, first, second);
    }

    template<class VC>
    void math_stroke<VC>::calc_join_with_normals(VC& vc, const vertex_dist& v0,
                                                const vertex_dist& v1, const vertex_dist& v2,
                                                double len1, double len2,
                                                const point_d& first, const point_d& second)
    {
        double dx1 = first.x;
        double dy1 = first.y;
        double dx2 = second.x;
        double dy2 = second.y;""")
    if path.name == "agg_vcgen_stroke.h":
        text = replace_once(text, "void width(double w) { m_stroker.width(w); }",
            """void width(double w)
        {
            m_stroker.width(w);
            m_haveNextNormal = false;
        }""")
        return replace_once(text, "        unsigned                   m_out_vertex;",
            """        unsigned                   m_out_vertex;
        point_d                    m_nextNormal;
        bool                       m_haveNextNormal = false;

        void emit_join(const vertex_dist& v0, const vertex_dist& v1, const vertex_dist& v2,
                       double len1, double len2);""")

    text = replace_once(text, "namespace agg\n{", """extern "C" {
volatile unsigned gnash_stroke_geometry_profile[2] = {};
}

namespace agg
{""")
    text = replace_once(text, "        m_status = ready;",
        "        m_haveNextNormal = false;\n        m_status = ready;")
    text = replace_once(text, "    unsigned vcgen_stroke::vertex(double* x, double* y)",
        """    void vcgen_stroke::emit_join(const vertex_dist& v0, const vertex_dist& v1,
                                  const vertex_dist& v2, double len1, double len2)
    {
        ++gnash_stroke_geometry_profile[0];
        const point_d first = m_haveNextNormal ? m_nextNormal : m_stroker.segment_normal(v0, v1, len1);
        if (m_haveNextNormal) ++gnash_stroke_geometry_profile[1];
        m_nextNormal = m_stroker.segment_normal(v1, v2, len2);
        m_haveNextNormal = true;
        m_stroker.calc_join_with_normals(m_out_vertices, v0, v1, v2, len1, len2,
                                         first, m_nextNormal);
    }

    unsigned vcgen_stroke::vertex(double* x, double* y)""")
    for position in ("case cap2:", "case close_first:"):
        text = replace_once(text, position, position + "\n                m_haveNextNormal = false;")
    if text.count("m_stroker.calc_join(m_out_vertices,") != 2:
        raise ValueError("Unexpected AGG stroke join call sites")
    return text.replace("m_stroker.calc_join(m_out_vertices,", "emit_join(")


def optimize_single_compound_style(data):
    data = replace_once(data, b'#include "agg_rasterizer_sl_clip.h"',
        b'''#include "agg_rasterizer_sl_clip.h"
#include <cstdint>

extern "C" {
extern bool gnash_single_style_raster;
extern bool gnash_direct_single_style;
extern volatile std::uint32_t gnash_single_style_rows;
}''')
    data = replace_once(data, b"        void add_style(int style_id);",
        b'''        void add_style(int style_id);
        unsigned sweep_single_style();
        unsigned select_single_style();

        template<bool outside, class Scanline>
        bool sweep_direct_single_style(Scanline& sl, int y) const
        {
            const auto cells = m_outline.scanline_cells(y);
            const unsigned alpha = outside ? aa_mask : m_master_alpha[m_min_style];
            int cover = 0;
            int span_x = cells[0]->x;
            unsigned i = 0;
            while (i < m_direct_cell_count) {
                const int x = cells[i]->x;
                int step = 0, area = 0;
                bool present = false;
                do {
                    const auto& cell = *cells[i++];
                    const bool left = (cell.left >= 0) != outside;
                    const bool right = (cell.right >= 0) != outside;
                    present |= left || right;
                    if (left != right) {
                        step += left ? cell.cover : -cell.cover;
                        area += left ? cell.area : -cell.area;
                    }
                } while (i < m_direct_cell_count && cells[i]->x == x);
                if (!present) continue;

                // Compound AGG emits a span between cells of this style even
                // when the row contains intervening cells of the other style.
                if (x > span_x) {
                    const auto value = calculate_alpha(cover << (poly_subpixel_shift + 1), alpha);
                    if (value) sl.add_span(span_x, x - span_x, value);
                }
                cover += step;
                span_x = x;
                if (area) {
                    sl.add_cell(x, calculate_alpha((cover << (poly_subpixel_shift + 1)) - area, alpha));
                    ++span_x;
                }
            }
            if (!sl.num_spans()) return false;
            sl.finalize(y);
            return true;
        }

        static AGG_INLINE void accumulate_cell(cell_info*& end, const cell_info* first,
                                               int x, int area, int cover)
        {
            if (end != first && end[-1].x == x) {
                end[-1].area += area;
                end[-1].cover += cover;
            } else {
                *end++ = {x, area, cover};
            }
        }''')
    data = replace_once(data, b"        unsigned   m_sl_len;",
        b"        unsigned   m_sl_len;\n        unsigned   m_direct_cell_count = 0;")
    data = replace_once(data, b"        m_sl_len    = 0;",
        b"        m_sl_len    = 0;\n        m_direct_cell_count = 0;")
    data = replace_once(data, b"            sl.reset_spans();\n\n            unsigned master_alpha = aa_mask;",
        b'''            sl.reset_spans();
            if (m_direct_cell_count) {
                return style_idx < 0 ? sweep_direct_single_style<true>(sl, scan_y)
                                     : sweep_direct_single_style<false>(sl, scan_y);
            }

            unsigned master_alpha = aa_mask;''')
    data = replace_once(data, b"        return m_ast[style_idx + 1] + m_min_style - 1;",
        b"        return m_direct_cell_count ? m_min_style : m_ast[style_idx + 1] + m_min_style - 1;")
    return replace_once(data, b"    unsigned rasterizer_compound_aa<Clip>::sweep_styles()\n    {",
        b'''    unsigned rasterizer_compound_aa<Clip>::select_single_style()
    {
        while (m_scan_y <= m_outline.max_y()) {
            const int y = m_scan_y++;
            const unsigned count = m_outline.scanline_num_cells(y);
            if (!count) continue;
            const auto cells = m_outline.scanline_cells(y);
            m_sl_start = cells[0]->x;
            m_sl_len = cells[count - 1]->x - m_sl_start + 1;
            for (unsigned i = 0; i < count; ++i) {
                if (cells[i]->left >= 0 || cells[i]->right >= 0) {
                    m_direct_cell_count = count;
                    ++gnash_single_style_rows;
                    return 1;
                }
            }
        }
        return 0;
    }

    template<class Clip>
    unsigned rasterizer_compound_aa<Clip>::sweep_single_style()
    {
        while (m_scan_y <= m_outline.max_y()) {
            const int y = m_scan_y++;
            const unsigned count = m_outline.scanline_num_cells(y);
            if (!count) continue;
            const auto cells = m_outline.scanline_cells(y);

            // Reserve disjoint slices per style. A sorted input cell adds at
            // most one new x to each slice, so no per-style histogram is needed.
            m_cells.allocate(count * 2, 256);
            auto empty = &m_cells[0];
            auto fill = &m_cells[count];
            const auto empty_begin = empty;
            const auto fill_begin = fill;
            for (unsigned i = 0; i < count; ++i) {
                const auto& src = *cells[i];
                const bool left = src.left >= 0;
                const bool right = src.right >= 0;
                if (left == right) {
                    // Both contributions cancel at this x, leaving a cell
                    // in the shared style just as in the general sweep.
                    if (left) accumulate_cell(fill, fill_begin, src.x, 0, 0);
                    else accumulate_cell(empty, empty_begin, src.x, 0, 0);
                    continue;
                }
                const int area = left ? src.area : -src.area;
                const int cover = left ? src.cover : -src.cover;
                accumulate_cell(fill, fill_begin, src.x, area, cover);
                accumulate_cell(empty, empty_begin, src.x, -area, -cover);
            }
            if (fill == fill_begin) continue;

            m_sl_start = cells[0]->x;
            m_sl_len = cells[count - 1]->x - m_sl_start + 1;
            m_ast.capacity(2, 64);
            m_ast.add(0);
            m_ast.add(1);
            m_styles[0] = {0, static_cast<unsigned>(empty - empty_begin), 0};
            m_styles[1] = {count, static_cast<unsigned>(fill - fill_begin), 0};
            ++gnash_single_style_rows;
            return 1;
        }
        return 0;
    }

    template<class Clip>
    unsigned rasterizer_compound_aa<Clip>::sweep_styles()
    {
        m_direct_cell_count = 0;
        if (m_min_style == m_max_style && gnash_single_style_raster) {
            return gnash_direct_single_style ? select_single_style() : sweep_single_style();
        }''')


def optimize_opaque_rgba_spans(data):
    data = replace_once(data, b'#include "agg_rendering_buffer.h"',
        b'''#include "agg_rendering_buffer.h"
#include <cstdint>

#if defined(__MIPSEL__)
#include <type_traits>
#include "bgra_span.h"
#endif

extern "C" {
extern bool gnash_opaque_spans;
extern volatile std::uint32_t gnash_opaque_span_profile[3];
#if defined(__MIPSEL__)
extern bool gnash_fast_opaque_coverage;
#endif
}''')
    begin = data.index(b"    class pixfmt_alpha_blend_rgba\n")
    end = data.index(b"        void blend_solid_vspan(", begin)
    body = data[begin:end]
    vertical = body.index(b"        void blend_vline(")
    body = replace_once(body[:vertical],
        b"""                calc_type alpha = (calc_type(c.a) * (cover + 1)) >> 8;
                if(alpha == base_mask)""",
        b"""                calc_type alpha = (calc_type(c.a) * (cover + 1)) >> 8;
#if defined(__MIPSEL__)
                constexpr bool nativeBgra = std::is_same<blender_type,
                    blender_rgba_pre<rgba8, order_bgra>>::value && sizeof(pixel_type) == 4;
                if (nativeBgra && cover == 255 && alpha < 255 && len >= 8 &&
                    !(reinterpret_cast<std::uintptr_t>(p) & 3u) &&
                    c.b <= c.a && c.g <= c.a && c.r <= c.a &&
                    gnash::h1::blendFullBgraSpan(reinterpret_cast<std::uint32_t*>(p),
                                               len, c.b, c.g, c.r, c.a)) {
                    return;
                }
#endif
                if(alpha == base_mask)""") + body[vertical:]
    marker = b"""        void blend_solid_hspan(int x, int y,
                               unsigned len, 
                               const color_type& c,
                               const int8u* covers)
        {
            if (c.a)
            {
                value_type* p = (value_type*)m_rbuf->row_ptr(x, y, len) + (x << 2);
"""
    body = replace_once(body, marker, b'''        void blend_solid_hspan(int x, int y,
                               unsigned len,
                               const color_type& c,
                               const int8u* covers)
        {
            if (c.a)
            {
                value_type* p = (value_type*)m_rbuf->row_ptr(x, y, len) + (x << 2);
                if (sizeof(pixel_type) == 4 && base_mask == 255 &&
                    c.a == 255 && len >= 8 && gnash_opaque_spans &&
                    !(reinterpret_cast<std::uintptr_t>(p) & 3u)) {
                    blend_opaque_span(p, len, c, covers);
                    return;
                }
''')
    blend = b'''        // For an opaque source, floor(255 * (cover + 1) / 256) == cover.
        template<bool fastCoverage>
        static AGG_INLINE void blend_opaque_span_impl(value_type* p, unsigned len,
                                                      const color_type& c, const int8u* covers)
        {
            pixel_type color;
            make_pix(reinterpret_cast<int8u*>(&color), c);
#if defined(__MIPSEL__)
            constexpr bool nativeBgra = std::is_same<blender_type,
                blender_rgba_pre<rgba8, order_bgra>>::value && sizeof(pixel_type) == 4;
            const std::uint32_t source = c.b | (std::uint32_t(c.g) << 8) | (std::uint32_t(c.r) << 16);
            if (fastCoverage && nativeBgra &&
                    gnash::h1::tryBlendVaryingBgraSpan(reinterpret_cast<std::uint32_t*>(p), len, source, covers)) {
                ++gnash_opaque_span_profile[0];
                gnash_opaque_span_profile[2] += len;
                return;
            }
#endif
            auto blend_pixel = [&](value_type* pixel, unsigned cover) {
                if (cover == 255) {
                    *reinterpret_cast<pixel_type*>(pixel) = color;
                    return;
                }
#if defined(__MIPSEL__)
                if (fastCoverage && nativeBgra) {
                    auto* dst = reinterpret_cast<std::uint32_t*>(pixel);
                    *dst = gnash::h1::blendOpaqueBgraPixel(*dst, source, cover);
                    return;
                }
#endif
                blender_type::blend_pix(pixel, c.r, c.g, c.b, cover, cover);
            };
            unsigned bulk = 0;
            const unsigned total = len;
            while (len >= 4) {
                std::uint32_t group;
                if (fastCoverage) {
                    // GCC lowers this unaligned load to LWL/LWR on the H1.
                    struct __attribute__((packed, may_alias)) CoverWord {
                        std::uint32_t bits;
                    };
                    group = reinterpret_cast<const CoverWord*>(covers)->bits;
                } else {
                    __builtin_memcpy(&group, covers, sizeof(group));
                }
                if (group == 0xffffffffu) {
                    auto* dst = reinterpret_cast<pixel_type*>(p);
                    dst[0] = color;
                    dst[1] = color;
                    dst[2] = color;
                    dst[3] = color;
                    p += 16;
                    bulk += 4;
                } else {
                    for (unsigned i = 0; i < 4; ++i, p += 4) {
                        blend_pixel(p, covers[i]);
                    }
                }
                covers += 4;
                len -= 4;
            }
            for (; len; --len, ++covers, p += 4) {
                blend_pixel(p, *covers);
            }
            ++gnash_opaque_span_profile[0];
            gnash_opaque_span_profile[1] += bulk;
            gnash_opaque_span_profile[2] += total - bulk;
        }

        static AGG_INLINE void blend_opaque_span(value_type* p, unsigned len,
                                                 const color_type& c, const int8u* covers)
        {
#if defined(__MIPSEL__)
            if (gnash_fast_opaque_coverage) {
                blend_opaque_span_impl<true>(p, len, c, covers);
                return;
            }
#endif
            blend_opaque_span_impl<false>(p, len, c, covers);
        }

'''
    body = replace_once(body, b"        void blend_solid_hspan(int x, int y,", blend + b"        void blend_solid_hspan(int x, int y,")
    return data[:begin] + body + data[end:]


def agg_source(path, data):
    if path.name == "agg_span_interpolator_linear.h":
        before = b"""    private:
        const trans_type* m_trans;
        dda2_line_interpolator m_li_x;"""
        start = data.index(b"    class span_interpolator_linear\n")
        end = data.index(b"//=====================================span_interpolator_linear_subdiv", start)
        section = replace_once(data[start:end], before, b"""        int horizontal_coordinate() const { return m_li_x.y(); }
        int vertical_coordinate() const { return m_li_y.y(); }
        void advance_horizontal() { ++m_li_x; }
        void begin_horizontal_at(int first, int past, unsigned len)
        {
            m_li_x = dda2_line_interpolator(first, past, len);
        }

""" + before)
        return data[:start] + section + data[end:]
    if path.name == "agg_path_storage.h":
        # Match the small temporary paths used by the H1 renderer. Coordinates
        # and command bytes are unchanged, and long paths can still grow.
        data = replace_once(data, b"typedef path_base<vertex_block_storage<double> > path_storage;",
                            b"typedef path_base<vertex_block_storage<double, 6, 64> > path_storage;")
        data = replace_once(data, b"    //----------------------------------------------------vertex_block_storage", b"""#if defined(__mips__)
    extern "C" void* h1_agg_path_alloc(std::size_t bytes);
    extern "C" bool h1_agg_path_free(void* memory);
#endif

    template<class T> T* allocate_path_storage(unsigned count)
    {
#if defined(__mips__)
        if(void* memory = h1_agg_path_alloc(count * sizeof(T))) return static_cast<T*>(memory);
#endif
        return pod_allocator<T>::allocate(count);
    }

    template<class T> void free_path_storage(T* memory, unsigned count)
    {
#if defined(__mips__)
        if(h1_agg_path_free(memory)) return;
#endif
        pod_allocator<T>::deallocate(memory, count);
    }

    //----------------------------------------------------vertex_block_storage""")
        data = replace_once(data, b"""        if(m_total_blocks)
        {
            T** coord_blk = m_coord_blocks + m_total_blocks - 1;
            while(m_total_blocks--)
            {
                pod_allocator<T>::deallocate(
                    *coord_blk,
                    block_size * 2 + 
                    block_size / (sizeof(T) / sizeof(unsigned char)));
                --coord_blk;
            }
            pod_allocator<T*>::deallocate(m_coord_blocks, m_max_blocks * 2);""", b"""        if(m_coord_blocks)
        {
            while(m_total_blocks)
            {
                free_path_storage(m_coord_blocks[--m_total_blocks], block_size * 2 +
                    block_size / (sizeof(T) / sizeof(unsigned char)));
            }
            free_path_storage(m_coord_blocks, m_max_blocks * 2);""")
        data = replace_once(data, b"pod_allocator<T*>::allocate((m_max_blocks + block_pool) * 2)",
                            b"allocate_path_storage<T*>((m_max_blocks + block_pool) * 2)")
        data = replace_once(data, b"pod_allocator<T*>::deallocate(m_coord_blocks, m_max_blocks * 2);",
                            b"free_path_storage(m_coord_blocks, m_max_blocks * 2);")
        return replace_once(data, b"pod_allocator<T>::allocate(block_size * 2 +",
                            b"allocate_path_storage<T>(block_size * 2 +")
    if path.name == "agg_span_gradient.h":
        begin = data.index(b"    class span_gradient\n")
        end = data.index(b"    struct gradient_linear_color", begin)
        body = data[begin:end]
        body = replace_once(body, b"        void generate(color_type* span,",
            b"""        color_type color_at_subpixel(int x, int y) const
        {
            int dd = m_d2 - m_d1;
            if (dd < 1) dd = 1;
            return color_at_subpixel(x, y, dd);
        }

    private:
        __attribute__((always_inline)) color_type color_at_subpixel(int x, int y, int dd) const
        {
            int d = m_gradient_function->calculate(x >> downscale_shift,
                                                   y >> downscale_shift, m_d2);
            d = ((d - m_d1) * (int)m_color_function->size()) / dd;
            if (d < 0) d = 0;
            if (d >= (int)m_color_function->size()) d = m_color_function->size() - 1;
            return (*m_color_function)[d];
        }

    public:
        void generate(color_type* span,""")
        body = replace_once(body, b"""                int d = m_gradient_function->calculate(x >> downscale_shift, 
                                                       y >> downscale_shift, m_d2);
                d = ((d - m_d1) * (int)m_color_function->size()) / dd;
                if(d < 0) d = 0;
                if(d >= (int)m_color_function->size()) d = m_color_function->size() - 1;
                *span++ = (*m_color_function)[d];""",
            b"                *span++ = color_at_subpixel(x, y, dd);")
        return data[:begin] + body + data[end:]
    if path.name == "agg_pixfmt_rgba.h":
        return optimize_opaque_rgba_spans(data)
    if path.name == "agg_rasterizer_compound_aa.h":
        data = replace_once(data, b'#include "agg_rasterizer_sl_clip.h"',
                            b'#include "agg_rasterizer_sl_clip.h"\n#include "audio.h"')
        data = replace_once(data, b"""            while(!is_stop(cmd = vs.vertex(&x, &y)))
            {
                add_vertex(x, y, cmd);""", b"""            unsigned edgeCount = 0;
            while(!is_stop(cmd = vs.vertex(&x, &y)))
            {
                if ((++edgeCount & 63u) == 0) gnash::h1::serviceAudioDuringEdges();
                add_vertex(x, y, cmd);""")
        return replace_once(optimize_single_compound_style(data),
            b"        unsigned sweep_styles();",
            b"        unsigned sweep_styles();\n        int scanline_y() const { return m_scan_y - 1; }")
    if path.name == "agg_renderer_scanline.h":
        # This header is generated only for the H1 Gnash renderer.
        data = replace_once(data, b'#include "agg_renderer_base.h"',
                            b'#include "agg_renderer_base.h"\n#include "audio.h"')
        for count, original in ((1, b"""            while(ras.sweep_scanline(sl))
            {
                ren.render(sl);"""), (1, b"""            while(ras.sweep_scanline(sl))
            {
                render_scanline_aa(sl, ren, alloc, span_gen);"""), (2, b"""            while((num_styles = ras.sweep_styles()) > 0)
            {
                typename ScanlineAA::const_iterator span_aa;""")):
            if data.count(original) != count:
                raise ValueError("Unexpected AGG scanline loop")
            loop = original.replace(b"            {\n", b"""            {
                if ((++rows & 15u) == 0) gnash::h1::serviceAudioDuringWork();
""")
            data = data.replace(original, b"            unsigned rows = 0;\n" + loop)
        data = replace_once(data, b'#include "audio.h"',
                            b'#include "audio.h"\n#include "agg_scanline_p.h"\n#include "compound_solid_span.h"\n\n'
                            b'extern "C" {\n'
                            b'extern volatile std::uint32_t gnash_packed_fill_rows;\n'
                            b'extern bool gnash_group_compound_solid;\n'
                            b'extern bool gnash_trace_uniform_mask_groups;\n}')
        begin = data.index(b"    void render_scanlines_compound_layered(")
        head, layered = data[:begin], data[begin:]
        layered = replace_once(layered, b"StyleHandler& sh)",
                               b"StyleHandler& sh, scanline_p8* packed = nullptr)")
        layered = replace_once(layered, b"            sl_aa.reset(min_x, ras.max_x());",
            b"""            sl_aa.reset(min_x, ras.max_x());
            if (packed) packed->reset(min_x, ras.max_x());""")
        layered = replace_once(layered, b"""                    if(ras.sweep_scanline(sl_aa, 0))
                    {
                        style = ras.style(0);
                        if(sh.is_solid(style))""", b"""                    style = ras.style(0);
                    const bool solidStyle = sh.is_solid(style);
                    if (packed) {
                        color_type color;
                        if (solidStyle || sh.opaque_gradient_row(style, ras.scanline_y(), color)) {
                            if (ras.sweep_scanline(*packed, 0)) {
                                if (solidStyle) color = sh.color(style);
                                render_scanline_aa_solid(*packed, ren, color);
                                ++gnash_packed_fill_rows;
                            }
                            continue;
                        }
                    }
                    if(ras.sweep_scanline(sl_aa, 0))
                    {
                        if(solidStyle)""")
        layered = replace_once(layered, b"""                        else
                        {
                            // Arbitrary span generator""", b"""                        else
                        {
                            color_type row_color;
                            if (!packed && sh.opaque_gradient_row(style, sl_aa.y(), row_color)) {
                                render_scanline_aa_solid(sl_aa, ren, row_color);
                                continue;
                            }
                            // Arbitrary span generator""")
        head = replace_once(head, b"    //=======================================render_scanlines_compound_layered", b"""    template<class Style, class Renderer>
    auto blend_direct_bitmap(Style& sh, Renderer& ren, int x, int y, unsigned len,
                             const cover_type* covers, unsigned style, int)
        -> decltype(sh.blendDirectBitmap(ren, x, y, len, covers, style))
    {
        return sh.blendDirectBitmap(ren, x, y, len, covers, style);
    }

    template<class Style, class Renderer>
    bool blend_direct_bitmap(Style&, Renderer&, int, int, unsigned,
                             const cover_type*, unsigned, long)
    {
        return false;
    }

    //=======================================render_scanlines_compound_layered""")
        layered = replace_once(layered, b"""                                sh.generate_span(color_span, 
                                                 span_aa->x, 
                                                 sl_aa.y(), 
                                                 len, 
                                                 style);

                                ren.blend_color_hspan(span_aa->x, 
                                                      sl_aa.y(), 
                                                      span_aa->len,
                                                      color_span,
                                                      span_aa->covers);""", b"""                                if (!packed || !blend_direct_bitmap(sh, ren, span_aa->x, sl_aa.y(),
                                        len, span_aa->covers, style, 0)) {
                                    sh.generate_span(color_span, span_aa->x, sl_aa.y(), len, style);
                                    ren.blend_color_hspan(span_aa->x, sl_aa.y(), len, color_span,
                                                          span_aa->covers);
                                }""")
        # Patch just the first (solid) branch, leaving varying colors alone.
        start_solid = layered.index(b"                                        color_type c = sh.color(style);")
        start_gradient = layered.index(b"                                    // Arbitrary span generator", start_solid)
        solid = layered[start_solid:start_gradient]
        solid = replace_once(solid, b"""                                        do
                                        {""", b"""                                        if (gnash_group_compound_solid && len >= 8) {
                                            if (gnash_trace_uniform_mask_groups)
                                                gnash::h1::addSolidLayer<true>(colors, dst_covers, src_covers, len, c);
                                            else
                                                gnash::h1::addSolidLayer<false>(colors, dst_covers, src_covers, len, c);
                                        } else do
                                        {""")
        layered = layered[:start_solid] + solid + layered[start_gradient:]
        return head + layered
    if path.name == "agg_math_stroke.h":
        text = data.decode("ascii")
        text = replace_once(text,
            "        void approximation_scale(double as) { m_approx_scale = as; }",
            """        void approximation_scale(double as)
        {
            m_approx_scale = as;
            m_arc_step_valid = false;
        }""")
        text = replace_once(text, "        double       m_width;",
            """        double arc_step()
        {
            if (!m_arc_step_valid) {
                m_arc_step = acos(m_width_abs / (m_width_abs + 0.125 / m_approx_scale)) * 2;
                m_arc_step_valid = true;
            }
            return m_arc_step;
        }

        double       m_width;""")
        text = replace_once(text, "        double       m_approx_scale;",
            """        double       m_approx_scale;
        double       m_arc_step;
        bool         m_arc_step_valid;""")
        text = replace_once(text, "        m_approx_scale(1.0),",
            """        m_approx_scale(1.0),
        m_arc_step(0),
        m_arc_step_valid(false),""")
        text = replace_once(text, "        m_width = w * 0.5;",
            "        m_arc_step_valid = false;\n        m_width = w * 0.5;")
        text = replace_once(text,
            "        da = acos(m_width_abs / (m_width_abs + 0.125 / m_approx_scale)) * 2;",
            "        da = arc_step();")
        text = replace_once(text,
            "            double da = acos(m_width_abs / (m_width_abs + 0.125 / m_approx_scale)) * 2;",
            "            double da = arc_step();")
        return reuse_stroke_normals(path, cache_stroke_arc_offsets(text)).encode("ascii")
    if path.name in {"agg_vcgen_stroke.h", "agg_vcgen_stroke.cpp"}:
        return reuse_stroke_normals(path, data.decode("ascii")).encode("ascii")
    if path.name == "agg_rasterizer_sl_clip.h":
        old = b"""    struct ras_conv_int
    {
        typedef int coord_type;
        static AGG_INLINE int mul_div(double a, double b, double c)
        {
            return iround(a * b / c);
        }"""
        new = b"""    struct ras_conv_int
    {
        typedef int coord_type;
        static AGG_INLINE int mul_div(int a, int b, int c)
        {
            if (a < -32767 || a > 32767 || b < -32767 || b > 32767 ||
                c == (-2147483647 - 1) || c == 0) {
                return iround(double(a) * b / c);
            }
            const int product = a * b;
            const int denominator = c < 0 ? -c : c;
            const int magnitude = product < 0 ? -product : product;
            const int rounded = (magnitude + denominator / 2) / denominator;
            return (product < 0) != (c < 0) ? -rounded : rounded;
        }"""
        if data.count(old) != 1:
            raise ValueError("Unexpected AGG integer clip conversion")
        data = data.replace(old, new)
        data = replace_once(data, b'#define AGG_RASTERIZER_SL_CLIP_INCLUDED',
            b'''#define AGG_RASTERIZER_SL_CLIP_INCLUDED

#ifdef GNASH_H1_DIRECT_UNCLIPPED_EDGES
#include <cstdint>
extern "C" {
extern volatile std::uint32_t gnash_direct_unclipped_edges;
extern volatile std::uint32_t gnash_direct_unclipped_edge_count;
}
#endif''')
        return replace_once(data, b"                unsigned f2 = clipping_flags(x2, y2, m_clip_box);",
            b"""                unsigned f2 = clipping_flags(x2, y2, m_clip_box);
                const bool inside = (m_f1 | f2) == 0;
#ifdef GNASH_H1_DIRECT_UNCLIPPED_EDGES
                const auto directMode = inside ? gnash_direct_unclipped_edges : 0u;
                if (directMode)
#else
                if (inside)
#endif
                {
                    // Preserve the coordinate conversion and line direction of case 0.
                    ras.line(Conv::xi(m_x1), Conv::yi(m_y1), Conv::xi(x2), Conv::yi(y2));
                    m_x1 = x2;
                    m_y1 = y2;
#ifdef GNASH_H1_DIRECT_UNCLIPPED_EDGES
                    if (directMode == 2) ++gnash_direct_unclipped_edge_count;
#endif
                    return;
                }""")
    if path.name != "agg_scanline_u.h":
        return data
    original = b"        scanline_u8_am(const AlphaMask& am) : base_type(), m_alpha_mask(&am) {}"
    if data.count(original) != 1:
        raise ValueError("Unexpected AGG masked scanline constructor")
    data = data.replace(original, original + b"\n        void attach_mask(const AlphaMask& am) { m_alpha_mask = &am; }")
    before = b"class scanline32_u8_am : public scanline32_u8"
    at = data.index(before)
    old = b"typedef scanline_u8           base_type;"
    if data[at:].count(old) != 1:
        raise ValueError("Unexpected AGG scanline base type")
    return data[:at] + data[at:].replace(old, b"typedef scanline32_u8         base_type;", 1)

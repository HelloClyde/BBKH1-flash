/* Native H1 audio for Gnash. GPL-3.0-or-later. */
#include "gnashconfig.h"
#include "audio.h"
#include "h1_time.h"
#include "IOChannel.h"
#include "AudioDecoder.h"
#include "GnashException.h"
#include "InputStream.h"
#include "MediaHandler.h"
#include "MediaParser.h"
#include "RunResources.h"
#include "SimpleBuffer.h"
#include "VideoConverter.h"
#include "VideoDecoder.h"
#include "raster_profile.h"
#include "sound_handler.h"

#include "mad.h"

#include <algorithm>
#include <array>
#include <cstring>

extern "C" {
int flash_pcm_open();
void flash_pcm_close();
void flash_pcm_pause(std::int16_t*, unsigned);
void flash_pcm_resume();
unsigned flash_pcm_writable();
void flash_pcm_write(const std::int16_t*, unsigned);
std::uint32_t h1ns_time_ms();
extern std::uint32_t flash_pcm_status[3];
extern std::uint32_t flash_pcm_played;

// Opened, submitted frames, nonzero frames, recovery count, peak amplitude,
// mix time in 32768-Hz ticks, MP3 frames, PCM-open failures, and played frames.
volatile std::uint32_t gnash_audio_profile[9] = {};
// Startup attempt count, startup open duration, lazy open duration (ms).
volatile std::uint32_t gnash_audio_open_timing[3] = {};
bool gnash_reuse_mix_scratch = true;
// Allocations, scratch reuses, and zero-valued tail samples skipped.
volatile std::uint32_t gnash_mix_scratch_profile[3] = {};
volatile std::uint32_t gnash_fixed_mix_scratch_calls = 0;
bool gnash_service_audio_edges = true;
// Edge checkpoints, refills from those checkpoints, and longest service gap in milliseconds.
volatile std::uint32_t gnash_audio_edge_profile[3] = {};
// Recoveries while retiring and submitting the ring, and longest refill in TCU ticks.
volatile std::uint32_t gnash_audio_refill_profile[3] = {};
}

namespace gnash {
namespace h1 {
namespace {

constexpr unsigned mixRate = 44100;
constexpr unsigned deviceRate = 32000;
constexpr unsigned blockFrames = 4096;
constexpr unsigned pcmMixSamples = 2 * ((blockFrames * mixRate + deviceRate - 1) / deviceRate);
constexpr unsigned ringFrames = 8192;
constexpr unsigned queueTarget = 6400;
constexpr unsigned serviceIntervalMs = 25;
constexpr int volumePercent = 20;
Audio* activeAudio = nullptr;
// The single active H1 pump mixes synchronously from separate input streams.
std::array<std::int16_t, pcmMixSamples> pcmMixScratch;

class MP3Decoder final : public media::AudioDecoder {
public:
    MP3Decoder()
    {
        mad_stream_init(&_stream);
        mad_stream_options(&_stream, MAD_OPTION_HALFSAMPLERATE);
        mad_frame_init(&_frame);
        mad_synth_init(&_synth);
    }
    ~MP3Decoder() override
    {
        mad_frame_finish(&_frame);
        mad_stream_finish(&_stream);
    }

    std::uint8_t* decode(const std::uint8_t* input, std::uint32_t size,
                         std::uint32_t& outputSize, std::uint32_t& consumed) override
    {
        constexpr unsigned capacity = mp3InputWindow;
        const unsigned copied = std::min(capacity, size);
        std::memcpy(_bytes.data(), input, copied);
        std::fill_n(_bytes.data() + copied, MAD_BUFFER_GUARD, 0);
        mad_stream_buffer(&_stream, _bytes.data(), copied + MAD_BUFFER_GUARD);
        const int status = mad_frame_decode(&_frame, &_stream);
        const auto* next = _stream.next_frame;
        consumed = next && next > _bytes.data() && next <= _bytes.data() + copied
            ? static_cast<std::uint32_t>(next - _bytes.data()) : copied;
        outputSize = 0;
        if (status != 0) return nullptr;

        mad_synth_frame(&_synth, &_frame);
        const auto& decoded = _synth.pcm;
        if (!decoded.samplerate || !decoded.length || (decoded.channels != 1 && decoded.channels != 2))
            return nullptr;

        ++gnash_audio_profile[6];
        const auto rate = decoded.samplerate;
        if (rate != _rate) {
            _phase = 0;
            _rate = rate;
        }
        const unsigned frames = (_phase + decoded.length * mixRate) / rate;
        outputSize = frames * 2 * sizeof(std::int16_t);
        auto pcm = std::make_unique<std::uint8_t[]>(outputSize);
        auto* output = reinterpret_cast<std::int16_t*>(pcm.get());
        for (unsigned i = 0; i < decoded.length; ++i) {
            const auto left = scale(decoded.samples[0][i]);
            const auto right = scale(decoded.samples[decoded.channels - 1][i]);
            _phase += mixRate;
            while (_phase >= rate) {
                *output++ = left;
                *output++ = right;
                _phase -= rate;
            }
        }
        return pcm.release();
    }

private:
    static std::int16_t scale(mad_fixed_t sample)
    {
        const auto value = static_cast<int>(sample >> (MAD_F_FRACBITS - 15));
        return std::max(-32768, std::min(32767, value));
    }

    mad_stream _stream;
    mad_frame _frame;
    mad_synth _synth;
    std::array<std::uint8_t, mp3InputWindow + MAD_BUFFER_GUARD> _bytes;
    unsigned _rate = 0;
    unsigned _phase = 0;
};

class FlashAudioMedia final : public media::MediaHandler {
public:
    std::string description() const override { return "H1 Flash audio"; }
    std::unique_ptr<media::AudioDecoder> createAudioDecoder(const media::AudioInfo& info) override
    {
        if (info.type != media::CODEC_TYPE_FLASH) throw MediaException("Unsupported H1 audio source");
        if (info.codec == media::AUDIO_CODEC_MP3) return std::make_unique<MP3Decoder>();
        return createFlashAudioDecoder(info);
    }
    std::unique_ptr<media::VideoDecoder> createVideoDecoder(const media::VideoInfo&) override
    {
        throw MediaException("No H1 video decoder");
    }
    std::unique_ptr<media::VideoConverter> createVideoConverter(media::ImgBuf::Type4CC,
                                                               media::ImgBuf::Type4CC) override
    {
        return nullptr;
    }
    media::VideoInput* getVideoInput(std::size_t) override { return nullptr; }
    media::AudioInput* getAudioInput(std::size_t) override { return nullptr; }
    void cameraNames(std::vector<std::string>&) const override {}
};

}

class Audio final : public sound::sound_handler {
public:
    explicit Audio(std::shared_ptr<media::MediaHandler> media)
        : sound_handler(media.get()), _media(std::move(media))
    {
        setFinalVolume(volumePercent);
    }
    ~Audio() override { closeAudio(); }

    int create_sound(std::unique_ptr<SimpleBuffer> data, const media::SoundInfo& info) override
    {
        const int id = sound_handler::create_sound(std::move(data), info);
        if (id >= 0) _declaredAudio = true;
        return id;
    }

    int create_checkpoint_sound(std::unique_ptr<IOChannel> input, std::size_t length,
                                const media::SoundInfo& info) override
    {
        const int id = sound_handler::create_checkpoint_sound(std::move(input), length, info);
        if (id >= 0) _declaredAudio = true;
        return id;
    }

    int createStreamingSound(const media::SoundInfo& info) override
    {
        const int id = sound_handler::createStreamingSound(info);
        if (id >= 0) _declaredAudio = true;
        return id;
    }

    void prepareStartup()
    {
        if (!_attempted && (_declaredAudio || hasInputStreams())) {
            ++gnash_audio_open_timing[0];
            openDevice(1);
        }
    }

    bool pump()
    {
        if (activeAudio != this) {
            if (!hasInputStreams()) return false;
            if (!_attempted) openDevice(2);
            if (!_available) return false;
            activeAudio = this;
        }
        return pumpAt(h1ns_time_ms());
    }

    void resetServiceClock() { _lastService = 0; }

    bool pumpAt(std::uint32_t now)
    {
        const auto gap = now - _lastService;
        if (gap < serviceIntervalMs) return false;
        if (_lastService && gap > gnash_audio_edge_profile[2])
            gnash_audio_edge_profile[2] = gap;
        _lastService = now;

        const auto start = rasterTicks();
        const auto recoveryBeforeRetire = flash_pcm_status[2];
        const unsigned queued = ringFrames - flash_pcm_writable();
        const auto recoveryBeforeWrite = flash_pcm_status[2];
        gnash_audio_refill_profile[0] += recoveryBeforeWrite - recoveryBeforeRetire;
        gnash_audio_profile[8] = flash_pcm_played;
        if (queued >= queueTarget) return false;
        const unsigned frames = std::min(blockFrames, queueTarget - queued);
        const unsigned inputFrames = (_phase + frames * mixRate) / deviceRate;
        // fetchSamples clears its output unless playback is paused.
        if (!gnash_reuse_mix_scratch || isPaused()) std::fill_n(_input.data(), inputFrames * 2, 0);
        fetchSamplesUsingScratch(_input.data(), inputFrames * 2, pcmMixScratch.data());

        unsigned offset = 0;
        auto peak = gnash_audio_profile[4];
        for (unsigned i = 0; i < frames; ++i) {
            const int mono = (_input[offset] + _input[offset + 1]) / 2;
            _output[i] = mono;
            peak = std::max(peak, static_cast<unsigned>(mono < 0 ? -mono : mono));
            offset += 2;
            _phase += mixRate - deviceRate;
            if (_phase >= deviceRate) {
                offset += 2;
                _phase -= deviceRate;
            }
        }
        flash_pcm_write(_output.data(), frames);
        gnash_audio_refill_profile[1] += flash_pcm_status[2] - recoveryBeforeWrite;
        gnash_audio_profile[1] += frames;
        gnash_audio_profile[2] = flash_pcm_status[1];
        gnash_audio_profile[3] = flash_pcm_status[2];
        gnash_audio_profile[4] = peak;
        const auto finish = rasterTicks();
        if (start && finish) {
            const auto elapsed = finish - start;
            gnash_audio_profile[5] += elapsed;
            if (elapsed > gnash_audio_refill_profile[2]) gnash_audio_refill_profile[2] = elapsed;
        }
        return true;
    }

protected:
    void plugInputStream(std::unique_ptr<sound::InputStream> stream) override
    {
        if (!_attempted || _available) sound_handler::plugInputStream(std::move(stream));
    }

private:
    void openDevice(unsigned timingIndex)
    {
        _attempted = true;
        const auto start = h1ns_time_ms();
        _available = flash_pcm_open() != 0;
        gnash_audio_open_timing[timingIndex] = h1ns_time_ms() - start;
        gnash_audio_profile[0] = _available;
        if (!_available) {
            ++gnash_audio_profile[7];
            stop_all_sounds();
        }
    }

    std::shared_ptr<media::MediaHandler> _media;
    std::array<std::int16_t, pcmMixSamples> _input;
    std::array<std::int16_t, blockFrames> _output;
    unsigned _phase = 0;
    std::uint32_t _lastService = 0;
    bool _declaredAudio = false;
    bool _attempted = false;
    bool _available = false;
};

std::shared_ptr<Audio> installAudio(RunResources& resources)
{
    auto media = std::make_shared<FlashAudioMedia>();
    auto audio = std::make_shared<Audio>(media);
    resources.setMediaHandler(std::move(media));
    resources.setSoundHandler(audio);
    return audio;
}

void pumpAudio(Audio& audio)
{
    audio.pump();
}

void prepareStartupAudio(Audio& audio)
{
    audio.prepareStartup();
}

extern "C" void flash_capture_keys_during_work(std::uint32_t tick);

void serviceAudioDuringWork()
{
    // The VM calls this after every queued action. Use one firmware clock
    // read for both deadlines, and sample again after a potentially long mix.
    const auto tick = h1_raw_tick_80hz();
    const bool mixed = activeAudio && activeAudio->pumpAt(tick * 25u);
    flash_capture_keys_during_work(mixed ? h1_raw_tick_80hz() : tick);
}

void serviceAudioDuringEdges()
{
    const auto tick = h1_raw_tick_80hz();
    flash_capture_keys_during_work(tick);
    if (!activeAudio || !gnash_service_audio_edges) return;
    ++gnash_audio_edge_profile[0];
    if (activeAudio->pumpAt(tick * 25u)) ++gnash_audio_edge_profile[1];
}

void pauseAudio()
{
    static_assert(pcmMixSamples >= ringFrames, "PCM pause needs one ring of scratch");
    flash_pcm_pause(pcmMixScratch.data(), pcmMixScratch.size());
}

void resumeAudio()
{
    if (!activeAudio) return;
    activeAudio->resetServiceClock();
    flash_pcm_resume();
    activeAudio->pump();
}

void closeAudio()
{
    activeAudio = nullptr;
    flash_pcm_close();
}

}
}

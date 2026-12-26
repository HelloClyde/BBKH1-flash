/* GPL-3.0-or-later. */
#pragma once

#include <memory>

namespace gnash {
class RunResources;
namespace h1 {

class Audio;
std::shared_ptr<Audio> installAudio(RunResources& resources);
void prepareStartupAudio(Audio& audio);
void pumpAudio(Audio& audio);
void pauseAudio();
void resumeAudio();
void serviceAudioDuringWork();

constexpr unsigned mp3InputWindow = 4096;
void serviceAudioDuringEdges();
void closeAudio();

}
}

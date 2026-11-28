// Text-to-speech via AVSpeechSynthesizer, rendered to a WAV file so the app can play it
// and drive lip sync from its loudness. Unlike `say`, this sees Premium/Enhanced and Personal voices.
//   devsay --list                      -> "quality<TAB>name<TAB>identifier" per English voice, best first
//   echo hi | devsay <voiceId> out.wav -> writes the file, exits 0
import AVFoundation

setvbuf(stdout, nil, _IONBF, 0)
let args = CommandLine.arguments
let synth = AVSpeechSynthesizer()
var file: AVAudioFile?

func fail(_ msg: String) -> Never {
  FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
  exit(1)
}

AVSpeechSynthesizer.requestPersonalVoiceAuthorization { _ in
  DispatchQueue.main.async {
    if args.count == 2 && args[1] == "--list" {
      let label: (AVSpeechSynthesisVoice) -> String = {
        $0.voiceTraits.contains(.isPersonalVoice) ? "Personal"
          : $0.quality == .premium ? "Premium" : $0.quality == .enhanced ? "Enhanced" : "Default"
      }
      let rank = ["Premium": 0, "Enhanced": 1, "Personal": 2, "Default": 3]
      AVSpeechSynthesisVoice.speechVoices()
        .filter { $0.language.hasPrefix("en") && !$0.voiceTraits.contains(.isNoveltyVoice) }
        .sorted { (rank[label($0)]!, $0.name) < (rank[label($1)]!, $1.name) }
        .forEach { print("\(label($0))\t\($0.name) (\($0.language))\t\($0.identifier)") }
      exit(0)
    }
    guard args.count == 3 else { fail("usage: devsay <voiceId> <out.wav> < text") }
    let text = String(data: FileHandle.standardInput.readDataToEndOfFile(), encoding: .utf8) ?? ""
    let u = AVSpeechUtterance(string: text)
    guard let voice = AVSpeechSynthesisVoice(identifier: args[1]) else { fail("unknown voice \(args[1])") }
    u.voice = voice
    synth.write(u) { buffer in
      guard let pcm = buffer as? AVAudioPCMBuffer else { return }
      if pcm.frameLength == 0 { // empty buffer = finished; drop the file first so its WAV header is finalized
        let ok = file != nil
        file = nil
        exit(ok ? 0 : 1)
      }
      do {
        if file == nil {
          file = try AVAudioFile(forWriting: URL(fileURLWithPath: args[2]), settings: pcm.format.settings,
                                 commonFormat: pcm.format.commonFormat, interleaved: pcm.format.isInterleaved)
        }
        try file!.write(from: pcm)
      } catch { fail("write failed: \(error)") }
    }
  }
}
RunLoop.main.run()

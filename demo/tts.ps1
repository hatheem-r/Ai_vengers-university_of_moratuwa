param([string]$Voice = "Microsoft David Desktop", [int]$Rate = 0)
Add-Type -AssemblyName System.Speech
$segs = Get-Content -Raw -Encoding UTF8 "$PSScriptRoot\narration.json" | ConvertFrom-Json
$out = "$PSScriptRoot\build\audio"
New-Item -ItemType Directory -Force $out | Out-Null
foreach ($s in $segs) {
  if ($s.text -like "*PLACEHOLDER*") { continue }
  $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $synth.SelectVoice($Voice); $synth.Rate = $Rate
  $synth.SetOutputToWaveFile("$out\$($s.id).wav")
  $synth.Speak($s.text)
  $synth.Dispose()
}

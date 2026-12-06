# The extraction fine-tune, start to end, logged to train\runs\<Name>\pipeline.log:
# label with the teacher -> build the dataset -> (stop for the hand review) -> train ->
# put the model in Ollama as qwen3-extract:<Name> -> score base vs fine-tuned on held-out documents.
#
#   powershell -ExecutionPolicy Bypass -File scripts\train\extract\run_extract_ft.ps1 -Corpus C:\path\nna-chatbot.jsonl
#   ... -Name ex1 -Docs 1500 -Teacher qwen3:14b -Epochs 2 -Lr 1e-4 -Rank 16 [-SkipReview]
#
# The first run stops after building the dataset so the 60 labels in review.html can be
# checked by hand; run it again with -SkipReview to train. Every step is resumable.
param(
    [Parameter(Mandatory = $true)][string]$Corpus,
    [string]$Name = "ex1", [int]$Docs = 1500, [string]$Teacher = "qwen3:14b",
    [double]$Epochs = 2, [double]$Lr = 1e-4, [int]$Rank = 16, [switch]$SkipReview
)
$ErrorActionPreference = "Continue"
$root = "C:\Users\user\Desktop\offline-analyzer"
$repo = "$root\offline-analyzer"
$train = "$root\train"
$data = "$train\data-extract"          # separate from train\data (the document-builder fine-tune)
$run = "$train\runs\$Name"
$here = "$repo\scripts\train\extract"
New-Item -ItemType Directory -Force $run | Out-Null
$log = "$run\pipeline.log"
function Say($text) { Add-Content $log "$(Get-Date -Format s) $text"; Write-Host $text }
$appPy = "$repo\.venv\Scripts\python.exe"   # the app's Python: labelling and evaluation need only the standard library
$trainPy = "$train\.venv\Scripts\python.exe" # the training environment (torch, peft, bitsandbytes)

if (-not (Test-Path "$data\prompts.jsonl")) {
    Say "choosing $Docs documents and requests"
    & $appPy "$here\make_prompts.py" $Corpus $data --docs $Docs *>> "$run\prompts.out"
}
Say "labelling with the teacher $Teacher (resumable; hours for 1,500 prompts)"
& $appPy "$here\label_with_teacher.py" $data --model $Teacher *>> "$run\label.out"
Say "building train / val / test"
& $appPy "$here\make_dataset.py" $data *>> "$run\dataset.out"
if (-not $SkipReview) {
    Say "STOP for review: open $data\review.html, check the 60 labels, then run again with -SkipReview"
    exit 0
}

$base = "$train\base\Qwen3-8B-from-ollama"
$cuda = & $trainPy -c "import torch; print(torch.cuda.is_available())" 2>&1
Say "cuda: $cuda"
if ("$cuda" -notmatch "True") { Say "STOP: no GPU in the training environment"; exit 1 }
foreach ($line in (ollama ps | Select-Object -Skip 1)) {
    $model = ($line -split "\s+")[0]
    if ($model) { ollama stop $model | Out-Null; Say "unloaded $model from the GPU" }
}
Say "training (QLoRA, max 2048 tokens per example)"
& $trainPy "$repo\scripts\train\train_qlora.py" --base $base --data $data --out $run --epochs $Epochs --lr $Lr --rank $Rank --max-tokens 2048 *>> "$run\train.out"
if (-not (Test-Path "$run\adapter\adapter_config.json")) { Say "STOP: training left no adapter (see train.out)"; exit 1 }
Say "export to Ollama as qwen3-extract:$Name"
& $trainPy "$repo\scripts\train\export_to_ollama.py" --adapter "$run\adapter" --base $base --name "qwen3-extract:$Name" --work $run --llama-cpp "$train\llama.cpp" *>> "$run\export.out"
Say "scoring qwen3:8b (base) vs qwen3-extract:$Name on the held-out documents"
& $appPy "$here\eval_extract.py" $data --models "qwen3:8b" "qwen3-extract:$Name" *>> "$run\eval.out"
Copy-Item "$data\eval_summary.json" "$run\eval_summary.json" -Force
Say "done: see $run\eval.out"

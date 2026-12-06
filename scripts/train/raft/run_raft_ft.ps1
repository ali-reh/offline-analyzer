# The RAFT fine-tune (answer from passages, cite [n], say "not found"), start to end,
# logged to train\runs\<Name>\pipeline.log. Same steps and environments as run_extract_ft.ps1.
#
#   powershell -ExecutionPolicy Bypass -File scripts\train\raft\run_raft_ft.ps1 -Corpus C:\path\nna-chatbot.jsonl
#   ... -Name r1 -Examples 3000 -Teacher qwen3:14b -SystemPrompt <app answer prompt> -Epochs 2 -Lr 1e-4 -Rank 16
#
# -SystemPrompt must be the prompt the app sends with passages at answer time, so the model
# is trained on exactly what it will see. Evaluation documents (retrieval benchmark, classification
# test sets) are excluded from training. Every step is resumable.
param(
    [Parameter(Mandatory = $true)][string]$Corpus,
    [string]$Name = "r1", [int]$Examples = 3000, [string]$Teacher = "qwen3:14b",
    [string]$SystemPrompt = "",
    [double]$Epochs = 2, [double]$Lr = 1e-4, [int]$Rank = 16
)
$ErrorActionPreference = "Continue"
$root = "C:\Users\user\Desktop\offline-analyzer"
$repo = "$root\offline-analyzer"
$train = "$root\train"
$data = "$train\data-raft"
$work = "$data\work"
$run = "$train\runs\$Name"
$here = "$repo\scripts\train\raft"
$sets = "$repo\data\datasets"
New-Item -ItemType Directory -Force $run, $work | Out-Null
$log = "$run\pipeline.log"
function Say($text) { Add-Content $log "$(Get-Date -Format s) $text"; Write-Host $text }
$appPy = "$repo\.venv\Scripts\python.exe"
$trainPy = "$train\.venv\Scripts\python.exe"

if (-not $SystemPrompt) {
    $SystemPrompt = Get-ChildItem "$repo\src" -Recurse -Filter "chat_answer*.md" | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $SystemPrompt -or -not (Test-Path $SystemPrompt)) { Say "STOP: pass -SystemPrompt <the app's answer prompt file>"; exit 1 }
Say "system prompt: $SystemPrompt"

if (-not (Test-Path "$work\contexts.jsonl")) {
    Say "building $Examples contexts (gold + BM25 hard negatives), evaluation documents excluded"
    & $appPy "$here\build_raft.py" contexts $Corpus $work --n $Examples --exclude "$sets\nna-retrieval\qrels\test.tsv" "$sets\nna-classification\test_ids.txt" *>> "$run\contexts.out"
}
Say "labelling with the teacher $Teacher (resumable; hours)"
& $appPy "$here\build_raft.py" label $work --system-prompt $SystemPrompt --model $Teacher *>> "$run\label.out"
Say "building train / val"
& $appPy "$here\build_raft.py" dataset $work $data --system-prompt $SystemPrompt *>> "$run\dataset.out"

$base = "$train\base\Qwen3-8B-from-ollama"
$cuda = & $trainPy -c "import torch; print(torch.cuda.is_available())" 2>&1
if ("$cuda" -notmatch "True") { Say "STOP: no GPU in the training environment"; exit 1 }
foreach ($line in (ollama ps | Select-Object -Skip 1)) {
    $model = ($line -split "\s+")[0]
    if ($model) { ollama stop $model | Out-Null }
}
Say "training (QLoRA, max 2048 tokens per example)"
& $trainPy "$repo\scripts\train\train_qlora.py" --base $base --data $data --out $run --epochs $Epochs --lr $Lr --rank $Rank --max-tokens 2048 *>> "$run\train.out"
if (-not (Test-Path "$run\adapter\adapter_config.json")) { Say "STOP: training left no adapter (see train.out)"; exit 1 }
Say "export to Ollama as qwen3-raft:$Name"
& $trainPy "$repo\scripts\train\export_to_ollama.py" --adapter "$run\adapter" --base $base --name "qwen3-raft:$Name" --work $run --llama-cpp "$train\llama.cpp" *>> "$run\export.out"
Say "scoring qwen3:8b vs qwen3-raft:$Name on held-out contexts"
& $appPy "$here\build_raft.py" eval $work --system-prompt $SystemPrompt --models "qwen3:8b" "qwen3-raft:$Name" *>> "$run\eval.out"
Copy-Item "$work\eval_summary.json" "$run\eval_summary.json" -Force
Say "done: see $run\eval.out"

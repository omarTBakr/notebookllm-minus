#!/bin/sh
# The app's reranker model on the graphics card, for evaluation runs only.
#
#   docker exec reranker sh -c 'cat $(find -L /models -name "*.gguf")' > reranker.gguf
#   sh evals/reranker-gpu.sh reranker.gguf
#   export EVAL_RERANKER_URL=http://host.docker.internal:8099
#
# Uses the llama.cpp server that is installed with Ollama.
export LD_LIBRARY_PATH=/usr/local/lib/ollama:/usr/local/lib/ollama/cuda_v13 GGML_BACKEND_PATH=/usr/local/lib/ollama/cuda_v13/libggml-cuda.so
exec /usr/local/lib/ollama/llama-server --model "${1:?path to bge-reranker-v2-m3-Q8_0.gguf}" --reranking --embedding --pooling rank --host 127.0.0.1 --port 8099 -c 8192 -np 4 -b 2048 -ub 2048 -ngl 99

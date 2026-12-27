# A small real language model on CPU: Qwen2.5 0.5B Instruct (Apache-2.0), served by llama.cpp (MIT).
# Both are pinned, and the download is refused if its checksum does not match.
FROM ghcr.io/ggml-org/llama.cpp@sha256:997afcc08f53e946733e60c3677171103c47cd0d588b68375f30eca3978a5647
ADD --checksum=sha256:74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db --chmod=444 \
    https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf \
    /model.gguf
USER 65534:65534
ENTRYPOINT ["/app/llama-server", "--model", "/model.gguf", "--alias", "qwen2.5-0.5b-instruct"]
CMD ["--host", "0.0.0.0", "--port", "8080", "--metrics", "--threads", "2", "--parallel", "2", "--ctx-size", "2048"]

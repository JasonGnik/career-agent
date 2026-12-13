# Local question encoder

The ONNX weights and tokenizer come from sentence-transformers/all-MiniLM-L6-v2,
revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41, Apache 2.0.
The upstream files are onnx/model_quint8_avx2.onnx and tokenizer.json.
The application verifies both SHA-256 digests before loading. No runtime download
or provider credentials are required.

The prototype catalog contains generic prompts adapted from public training
families and manually reviewed, de-identified question inventory patterns.
It contains no candidate answers. Each query is encoded separately to keep
dynamic quantization independent of the other questions in a batch. All
vectors stay in process memory. The cache stores family rankings only.

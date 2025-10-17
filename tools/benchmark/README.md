# Eva Benchmark

A comprehensive benchmarking tool for Automatic Speech Recognition (ASR) and Text-to-Speech (TTS) systems with configurable metrics and pricing tracking.

## Features

- **ASR Evaluation**: Word Error Rate (WER), Character Error Rate (CER), Sentence Error Rate (SER)
- **TTS Evaluation**: Mean Opinion Score (MOS), Spectral Distance, Mel-Cepstral Distortion (MCD)
- **Cost Tracking**: Real-time pricing calculation for different providers
- **Parallel Processing**: Configurable concurrent request handling
- **Multiple Output Formats**: CSV and JSON result export
- **Configurable**: YAML-based configuration for pricing and feature toggles

## Project Structure

```
eva-bench/
├─ data/
│  ├─ asr/
│  │  ├─ audio/                  # .wav mono 8k/16k PCM suggested
│  │  │  ├─ sample1.wav
│  │  │  └─ sample2.wav
│  │  └─ refs.csv                # file,reference_text
│  └─ tts/
│     └─ prompts.txt             # one prompt per line
├─ config.yaml                    # pricing + toggles
├─ eva_benchmark.py               # main script (ASR + TTS)
├─ requirements.txt
└─ README.md
```

## Installation

1. Clone or download this repository
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

## Configuration

Edit `config.yaml` to configure:

- **Pricing**: Set cost per token/minute for different providers
- **Features**: Enable/disable ASR or TTS evaluation
- **Metrics**: Choose which evaluation metrics to calculate
- **Output**: Configure result formats and directories
- **Performance**: Set batch sizes, timeouts, and parallel requests

### Example Configuration

```yaml
pricing:
  asr:
    provider_a: 0.001  # $0.001 per minute
  tts:
    provider_a: 0.0005  # $0.0005 per character

features:
  asr:
    enabled: true
    metrics:
      - word_error_rate
      - character_error_rate
  tts:
    enabled: true
    metrics:
      - mean_opinion_score
```

## Usage

### Basic Usage

Run both ASR and TTS benchmarks:
```bash
python eva_benchmark.py
```

### ASR Only

```bash
python eva_benchmark.py --asr
```

### TTS Only

```bash
python eva_benchmark.py --tts
```

### Custom Paths

```bash
python eva_benchmark.py \
  --audio-dir data/asr/audio \
  --refs-file data/asr/refs.csv \
  --prompts-file data/tts/prompts.txt \
  --output-dir results \
  --config config.yaml
```

### Command Line Options

- `--config`: Configuration file path (default: config.yaml)
- `--asr`: Run ASR benchmark only
- `--tts`: Run TTS benchmark only
- `--audio-dir`: Audio files directory (default: data/asr/audio)
- `--refs-file`: Reference texts CSV file (default: data/asr/refs.csv)
- `--prompts-file`: TTS prompts file (default: data/tts/prompts.txt)
- `--output-dir`: Output directory (default: results)

## Data Formats

### ASR Audio Files

- **Format**: WAV files (mono, 8kHz or 16kHz PCM recommended)
- **Location**: `data/asr/audio/`
- **Naming**: Any filename ending with `.wav`

### ASR Reference Texts

- **Format**: CSV file with columns `file,reference_text`
- **Location**: `data/asr/refs.csv`
- **Example**:
  ```csv
  file,reference_text
  sample1.wav,"Hello world, this is a sample audio file."
  sample2.wav,"The quick brown fox jumps over the lazy dog."
  ```

### TTS Prompts

- **Format**: Text file with one prompt per line
- **Location**: `data/tts/prompts.txt`
- **Example**:
  ```
  Hello world, this is a sample prompt for text-to-speech testing.
  The quick brown fox jumps over the lazy dog.
  ```

## Output

Results are saved in the specified output directory with:

- **CSV Format**: `benchmark_results.csv` - Tabular data for analysis
- **JSON Format**: `benchmark_results.json` - Structured data for integration

### Result Fields

- `file_name`: Name of the processed file
- `reference`: Ground truth text
- `predicted`: Model output
- `metrics`: Dictionary of calculated metrics
- `cost`: Estimated cost for processing
- `processing_time`: Time taken for processing

## Metrics

### ASR Metrics

- **Word Error Rate (WER)**: Percentage of words incorrectly transcribed
- **Character Error Rate (CER)**: Percentage of characters incorrectly transcribed
- **Sentence Error Rate (SER)**: Percentage of sentences with any errors

### TTS Metrics

- **Mean Opinion Score (MOS)**: Subjective quality rating (1-5 scale)
- **Spectral Distance**: Objective measure of spectral differences
- **Mel-Cepstral Distortion (MCD)**: Measure of spectral envelope differences

## Performance

- **Parallel Processing**: Configurable concurrent requests
- **Batch Processing**: Process multiple files simultaneously
- **Retry Logic**: Automatic retry for failed requests
- **Timeout Handling**: Configurable request timeouts

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests if applicable
5. Submit a pull request

## License

This project is open source. Please check the license file for details.

## Support

For issues and questions:
1. Check the documentation
2. Review the configuration options
3. Check the logs for error messages
4. Open an issue on the project repository

## Roadmap

- [ ] Support for additional ASR/TTS providers
- [ ] Real-time evaluation dashboard
- [ ] Advanced statistical analysis
- [ ] Integration with cloud services
- [ ] Custom metric plugins

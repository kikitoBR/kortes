# Bundled models

## face_detection_yunet_2023mar.onnx

YuNet face detector, loaded through `cv2.FaceDetectorYN` in
`src/media/face_detection.py`.

- Source: https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet
  (downloaded from
  https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx)
- SHA-256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- License: MIT, Copyright (c) 2020 Shiqi Yu (see `LICENSE-yunet`)

## talking_face_lr_asd.onnx

LR-ASD, which tells whether a face is the one talking from its pictures and the sound, run with
`onnxruntime` in `src/media/talking_face.py`.

- Source: https://github.com/Junhua-Liao/LR-ASD at `1b6dcd2d8fc2895683de6508ec6294ec47d388ca`,
  `weight/pretrain_AVA.model` (SHA-256 `85e6c77fc981595234790d1e128ebb60352d37726b2445e0ef8891e2512fe9e3`),
  the weights trained on AVA-ActiveSpeaker only
- Converted with `torch.onnx.export` (opset 17): input `audio` (n, 4t, 13) MFCCs and `faces` (n, t, 112, 112)
  grey 0-255 at 25 fps; output `margin` (n, t), the "talking" logit minus the "quiet" one. The audio pooling was
  written as the equal `MaxPool2d`, and both answers differ by less than 0.00001
- SHA-256: `10e99fbb3c86b63a71ac11cd1114a306ea435c34566848dc886f3872933f16f4`
- License: MIT, Copyright (c) 2025 Liao Junhua (see `LICENSE-lr-asd`)

The models live under `src/` so they ship in the Docker image (`COPY src/`) and
in the docker-compose bind mount (`./backend/src:/app/src`).

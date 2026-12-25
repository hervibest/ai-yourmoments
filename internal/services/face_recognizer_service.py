import cv2
import onnxruntime as ort
from insightface.app import FaceAnalysis

from internal.services.image_files import InvalidJob


class FaceRecognizer:
    def __init__(self, model_name="buffalo_l"):
        cuda = "CUDAExecutionProvider" in ort.get_available_providers()
        provider = "CUDAExecutionProvider" if cuda else "CPUExecutionProvider"
        self.app = FaceAnalysis(name=model_name, providers=[provider])
        self.app.prepare(ctx_id=0 if cuda else -1)

    def process_faces(self, image_path: str, photo_id: str):
        image = cv2.imread(image_path)
        if image is None:
            raise InvalidJob("Unreadable image")
        faces = self.app.get(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        boxes = [face.bbox.tolist() for face in faces]
        embeddings = [
            (photo_id, face_id, face.embedding.tolist())
            for face_id, face in enumerate(faces)
        ]
        return boxes, embeddings, image

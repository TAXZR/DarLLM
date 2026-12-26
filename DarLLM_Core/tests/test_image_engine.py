import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.core.image_manager import ImageManager


class ImageEngineTests(unittest.TestCase):
    def test_image_inspect_and_ingest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / 'data' / 'workspace'
            workspace.mkdir(parents=True)
            source = workspace / 'test.png'
            Image.new('RGB', (320, 200), (10, 20, 30)).save(source)

            manager = ImageManager(root)
            info = manager.inspect(source)
            self.assertEqual(info['width'], 320)
            self.assertEqual(info['height'], 200)
            self.assertEqual(info['format'], 'PNG')

            ingested = manager.ingest(source)
            self.assertTrue(ingested['id'])
            self.assertEqual(len(manager.list_images()), 1)


if __name__ == '__main__':
    unittest.main()

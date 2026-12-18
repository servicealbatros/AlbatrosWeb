import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import dsm_reception_photos as photos


class PhotoEvidenceTests(unittest.IsolatedAsyncioTestCase):
    def row(self):
        return {'id': '123', 'pictures': [
            {'id': '8', 'extension': 'jpg', 'picture_type': '', 'url': '/pictures/8', 'uid': 'version-a'},
            {'id': '9', 'extension': 'jpg', 'picture_type': 'odometer', 'url': '/pictures/9'},
            {'id': '10', 'extension': 'pdf', 'picture_type': 'normal', 'url': '/pictures/10'},
        ]}

    async def test_unlabelled_image_is_verified_once_and_bound_to_exact_order_and_picture(self):
        with tempfile.TemporaryDirectory() as root:
            row = self.row()
            reader = AsyncMock(return_value=[{'picture': row['pictures'][0], 'data': 'data:image/jpeg;base64,FAKE'}])
            with patch.object(photos, 'read_images', reader), patch.object(photos, 'inspect_image', return_value={'category': 'rear', 'confidence': 'high'}) as vision:
                await photos.enrich([row], root)
                reader.assert_awaited_once_with('123', ['8'])  # No PDF or already tagged odometer.
                self.assertEqual(photos.category('123', row['pictures'][0], row['photo_evidence']), ('rear', 'visual'))
                await photos.enrich([row], root)
                self.assertEqual(reader.await_count, 1)
                self.assertEqual(vision.call_count, 1)
            saved = (Path(root)/'dsm_reception_photo_evidence.json').read_text()
            self.assertNotIn('/pictures/', saved)
            self.assertNotIn('base64', saved)
            self.assertNotIn('123', json.loads(saved))
            self.assertEqual(photos.category('124', row['pictures'][0], row['photo_evidence']), ('', ''))
            changed = deepcopy(row['pictures'][0]); changed['uid'] = 'version-b'
            self.assertEqual(photos.category('123', changed, row['photo_evidence']), ('', ''))
            delivery = deepcopy(row['pictures'][0]); delivery['url'] = '/pictures/8?delivery=renewed'
            self.assertEqual(photos.category('123', delivery, row['photo_evidence']), ('rear', 'visual'))
            await photos.enrich([], root)
            self.assertEqual(json.loads((Path(root)/'dsm_reception_photo_evidence.json').read_text()), {})

    async def test_changed_gallery_during_read_cannot_inherit_classification(self):
        row = self.row(); changed = {**row['pictures'][0], 'uid': 'different-file'}
        with tempfile.TemporaryDirectory() as root, patch.object(photos, 'read_images', AsyncMock(return_value=[{'picture': changed, 'data': 'fake'}])), patch.object(photos, 'inspect_image') as vision:
            await photos.enrich([row], root)
            vision.assert_not_called()
            self.assertEqual(photos.category('123', row['pictures'][0], row['photo_evidence']), ('', ''))

    async def test_unavailable_vision_leaves_review_and_does_not_retry_every_refresh(self):
        row = self.row()
        with tempfile.TemporaryDirectory() as root, patch.object(photos, 'read_images', AsyncMock(return_value=[{'picture': row['pictures'][0], 'data': 'fake'}])) as read, patch.object(photos, 'inspect_image', side_effect=RuntimeError('unavailable')):
            await photos.enrich([row], root)
            await photos.enrich([row], root)
            self.assertEqual(read.await_count, 1)
            self.assertEqual(photos.category('123', row['pictures'][0], row['photo_evidence']), ('', ''))
            self.assertEqual(photos.category('123', row['pictures'][1]), ('km', 'native'))

    async def test_low_confidence_or_unrelated_photos_never_approve_an_angle(self):
        p = self.row()['pictures'][0]; key = photos.fingerprint('123', p)
        for value in [{'category': 'front', 'confidence': 'low'}, {'category': 'other', 'confidence': 'high'}, {'category': 'unclear', 'confidence': 'high'}]:
            self.assertEqual(photos.category('123', p, {key: value}), ('', ''))

    def test_vision_response_is_restricted_and_does_not_persist_other_image_text(self):
        response = Mock(); response.responses.create.return_value = SimpleNamespace(output_text='{"category":"front","confidence":"high","registration":"DO NOT KEEP"}')
        client = Mock(); client.with_options.return_value = response
        with patch('vision._client', return_value=client):
            self.assertEqual(photos.inspect_image('data:image/jpeg;base64,FAKE'), {'category': 'front', 'confidence': 'high'})
        self.assertFalse(response.responses.create.call_args.kwargs['store'])


if __name__ == '__main__':
    unittest.main()

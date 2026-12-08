import unittest

from cognito_webhook import normalize_entry


class CognitoFieldMappingTests(unittest.TestCase):
    def payload(self, **fields):
        return {
            'Form': {'Id': '1257', 'InternalName': 'solicitudes'},
            'Entry': {'Version': 1, 'Status': 'Submitted', 'Action': 'Submit'},
            'Id': '12',
            'Estatus': 'Aprobado',
            'Plataforma': 'ECOTECPLAST',
            'FolioDeSolicitud': '12539',
            'TipoDeMovimiento': 'Alta',
            **fields,
        }

    def test_real_form_document_link_name(self):
        item = normalize_entry(self.payload(
            **{'LigaDelDocumento/Formulario': 'https://example.test/12539.xlsx'}))
        self.assertEqual(item['document_url'], 'https://example.test/12539.xlsx')

    def test_legacy_document_link_name(self):
        item = normalize_entry(self.payload(
            LigaDelDocumento='https://example.test/manual.docx'))
        self.assertEqual(item['document_url'], 'https://example.test/manual.docx')


if __name__ == '__main__':
    unittest.main()

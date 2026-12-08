"""Gerador do diagrama unifilar BESS (tools/gerar_unifilar.py): dados sintéticos sobre um modelo no formato Araxá."""
import ezdxf

from backend import drawing
from tests.test_carimbo import _carimbo_def, _folha
from tools import gerar_unifilar as gu

DADOS = {
    "projeto": {"nome": "USINA TESTE", "endereco": "CIDADE / UF", "nivel": "PROJETO BÁSICO", "numero_araxa": "0000-XX",
                "titulo": "DIAGRAMA UNIFILAR", "data": "08/12/2026", "revisao": {"rev": "0A", "descr": "EMISSÃO"}},
    "se": {"nome": "SE TESTE", "tensao_kv": 34.5, "injecao_por_circuito_mw": 15.0},
    "su": {"trafo": {"potencia_mw": 7.4, "relacao": "34,5 / 0,69 - 0,69 kV", "modelo": "MVS"},
           "aux": {"potencia_mw": 0.2, "relacao": "0,69 / 0,40 kV"}, "containers": 4,
           "container": {"modelo": "C1", "energia_mwh": 7.144, "pcs": 4, "racks": 8},
           "pcs": {"modelo": "P1", "potencia_mw": 0.45}, "protecao": "50/51"},
    "linha_aerea": {"cabo": "CAL - 650 kcmil"},
    "trechos_su": [{"de": 3, "para": 2, "secao": "185", "m": 37.5}, {"de": 2, "para": 1, "secao": "300", "m": 37.5}],
    "secao_tronco": "630",
    "bess": [{"n": 1, "aerea_m": 1000.0, "circuitos": [{"su1_pr_m": 90.0, "pr_se_m": 80.0}, {"su1_pr_m": 100.0, "pr_se_m": 85.0}]},
             {"n": 2, "aerea_m": 1100.0, "circuitos": [{"su1_pr_m": 95.0, "pr_se_m": 81.0}, {"su1_pr_m": 105.0, "pr_se_m": 86.0}]}],
    "futuras": {"su": [6], "descr": "AUGMENTATION", "containers_por_ano": {"3": 1, "6": 1}},
}


def _modelo(tmp_path):
    d = ezdxf.new("R2018", setup=True)
    _carimbo_def(d)
    _folha(d, "01", 1)
    d.layouts.delete("Layout1")
    ps = _folha(d, "02", 2)
    ps.add_viewport(center=(413, 422), size=(730, 352), view_center_point=(0, 0), view_height=352)
    p = tmp_path / "modelo.dxf"
    d.saveas(p)
    return p


def test_usina_calcula_potencias_e_ordem_das_su():
    u = gu.Usina(DADOS)
    assert [c["tag"] for c in u.circ] == ["BESS1-C1", "BESS1-C2", "BESS2-C1", "BESS2-C2"]
    assert u.circ[1]["sus"] == [4, 5, 6]  # da SE para a ponta
    assert u.n_su == 12 and u.n_fut == 2
    assert u.trecho_mw(3) == (7.4 * 3, 0.45 * 16 * 3)
    assert round(u.mwh_su, 3) == 28.576


def test_gera_folhas_com_carimbo_viewport_e_desenho(tmp_path):
    doc = gu.gerar(DADOS, _modelo(tmp_path))
    assert doc.layouts.names_in_taborder()[1:] == ["01", "02", "03", "04"]
    assert not doc.audit().errors
    j = drawing.to_json(doc)
    for k, L in enumerate(j["layouts"][1:], 2):
        f = {x["tag"]: x["value"] for x in L["fields"] if x["kind"] == "carimbo"}
        assert f["N"] == f"{k:02d}" and f["NOME_PROJETO"] == "USINA TESTE"
        vp = L["viewports"][0]
        assert vp["locked"] and abs(vp["scale"] - 1) < 1e-6
        m = vp["m"]  # centro do quadro da folha no model cai no centro do viewport no papel
        cx, cy = (k - 2) * gu.PASSO + gu.W / 2, gu.H / 2
        assert abs(m[0] * cx + m[2] * cy + m[4] - vp["center"][0]) < 1e-6
    textos = {e.dxf.text for e in doc.modelspace().query("TEXT")}
    assert {"BESS1-C1", "BESS2-C2", "BESS2-SU6", "TOTAL"} <= textos
    assert "+1 cont. anos 3, 6" in textos
    assert "24 SU" not in textos and "12 SU" in textos  # total calculado, não digitado

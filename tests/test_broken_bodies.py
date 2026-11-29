"""The Validation Check flags bodies that cannot be meshed."""



def _broken_scene(*objs):
    import types
    from hertzon.model.validate import broken_body_notes
    design = types.SimpleNamespace(live_objects=lambda: [types.SimpleNamespace(
        name=n, model=True, history=[types.SimpleNamespace(kind=k, props=p)]) for n, k, p, _ in objs])
    tess = {n: types.SimpleNamespace(dim=t[0], bbox=t[1], volume=t[2]) for n, _, _, t in objs}
    return broken_body_notes(design, tess)


_SOLID = (3, (0, 0, 0, 0.01, 0.01, 0.01), 1e-6)


def test_a_clean_model_has_no_broken_bodies():
    sheet_on_solid = (2, (0.0, 0.0, 0.01, 0.01, 0.01, 0.01), 0.0)          # on the top face of the solid
    assert _broken_scene(("Body", "CreateBox", {}, _SOLID), ("Sheet", "CreateRectangle", {}, sheet_on_solid)) == []


def test_an_import_that_is_a_surface_or_a_curve_is_named_with_its_body():
    imp = {"File": "C:\\x\\part.step", "Body": "2"}
    out = _broken_scene(("Body", "CreateBox", {}, _SOLID), ("Face", "Import", imp, (2, (0.5, 0.5, 0.5, 0.6, 0.6, 0.5), 0.0)),
                        ("Wire", "Import", imp, (1, (0.0, 0.0, 0.0, 0.01, 0.0, 0.0), 0.0)))
    texts = {m.split("'")[1] if m.startswith("'") else m.split("'")[1]: m for _, m in out}
    assert "Body 2 of part.step" in texts["Face"] and "outside every solid" in texts["Face"] and "not a solid" in texts["Face"]
    assert "imported as a curve" in texts["Wire"]
    assert len(out) == 2                                                    # one message per object


def test_a_solid_without_volume_and_a_loose_sheet_are_named():
    flat = (3, (0, 0, 0, 0.01, 0.01, 1e-12), 1e-24)
    out = _broken_scene(("Body", "CreateBox", {}, _SOLID), ("Flat", "CreateBox", {}, flat),
                        ("Loose", "CreateRectangle", {}, (2, (0.1, 0.1, 0.1, 0.11, 0.11, 0.1), 0.0)))
    names = {m.split("'")[1] for _, m in out}
    assert names == {"Flat", "Loose"} and all(lv == "warning" for lv, _ in out)

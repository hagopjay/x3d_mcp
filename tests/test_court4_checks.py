"""The file-stateable misses of blind court 4 (validation/court4_checks.py): each mistake, its corrected twin, and
the neighbours the check must leave alone. Court 4 is a seen set; these are a fix confirmation on it."""
from x3d_mcp.validation.semantic import semantic_diagnostics

NAMES = ("drag-hit-point-as-position", "action-key-code", "follower-jumps", "bind-on-release", "use-with-fields",
         "set-entry-as-metadata")
BOX = "<Transform DEF='X'><Shape><Appearance><Material/></Appearance><Box/></Shape>{}</Transform>"
ROUTE = "<ROUTE fromNode='{}' fromField='{}' toNode='{}' toField='{}'/>"


def checks(body):
    text = f"<X3D profile='Full' version='4.0'><head/><Scene>{body}</Scene></X3D>"
    return [d.check for d in semantic_diagnostics(text) if d.check in NAMES]


def test_a_drag_sensor_hit_point_routed_to_a_position():
    body = BOX.format("<PlaneSensor DEF='P'/>")
    assert checks(body + ROUTE.format("P", "trackPoint_changed", "X", "translation")) == ["drag-hit-point-as-position"]
    assert checks(body + ROUTE.format("P", "trackPoint_changed", "X", "set_translation")) == ["drag-hit-point-as-position"]
    assert checks(body + ROUTE.format("P", "translation_changed", "X", "translation")) == []
    assert checks(body + ROUTE.format("P", "trackPoint_changed", "X", "scale")) == []


def test_browser_key_codes_compared_with_action_keys():
    script = ("<KeySensor DEF='K'/><Script DEF='S'><field name='k' type='SFInt32' accessType='inputOnly'/>"
              "<![CDATA[ecmascript: function k(v) {{ if (v {}) print('right'); }}]]></Script>")
    press = ROUTE.format("K", "actionKeyPress", "S", "k")
    assert checks(script.format("== 39") + press) == ["action-key-code"]
    assert checks(script.format("=== 37") + press) == ["action-key-code"]
    assert checks(script.format("== 20") + press) == []
    assert checks(script.format("== 39") + ROUTE.format("K", "keyPress", "S", "k")) == []     # not the action-key field
    assert checks(script.format("> 390") + press) == []


def test_a_target_routed_to_a_followers_set_value():
    body = BOX.format("<PlaneSensor DEF='P'/>") + "<PositionDamper DEF='D'/>" + ROUTE.format("D", "value_changed", "X", "translation")
    assert checks(body + ROUTE.format("P", "translation_changed", "D", "set_value")) == ["follower-jumps"]
    assert checks(body + ROUTE.format("P", "translation_changed", "D", "set_destination")) == []
    both = ROUTE.format("P", "translation_changed", "D", "set_destination") + ROUTE.format("P", "trackPoint_changed", "D", "set_value")
    assert checks(body + both) == []                                                      # a reset beside a real target
    chaser = BOX.format("<PlaneSensor DEF='P'/>") + "<ColorChaser DEF='D'/>" + ROUTE.format("P", "isActive", "D", "set_value")
    assert checks(chaser) == ["follower-jumps"]


def test_a_press_and_release_routed_to_set_bind():
    body = BOX.format("<TouchSensor DEF='T'/>") + "<Viewpoint DEF='V' description='close'/>"
    assert checks(body + ROUTE.format("T", "isActive", "V", "set_bind")) == ["bind-on-release"]
    assert checks(body + ROUTE.format("T", "isOver", "V", "set_bind")) == []              # bound while hovering: can be meant
    trigger = "<BooleanFilter DEF='F'/>" + ROUTE.format("T", "isActive", "F", "set_boolean") + ROUTE.format("F", "inputTrue", "V", "set_bind")
    assert checks(body + trigger) == []


def test_a_use_that_writes_fields_of_its_own():
    assert checks(BOX.format("") + "<Transform USE='X' translation='3 0 0'/>") == ["use-with-fields"]
    assert checks(BOX.format("") + "<Transform USE='X'/>") == []
    assert checks(BOX.format("") + "<Group><Transform USE='X' containerField='children' class='leg' id='l2'/></Group>") == []
    assert checks(BOX.format("") + "<Transform translation='3 0 0'><Transform USE='X'/></Transform>") == []
    proto = ("<ProtoDeclare name='Ball'><ProtoBody><Group/></ProtoBody></ProtoDeclare><ProtoInstance DEF='B' name='Ball'/>"
             "<ProtoInstance USE='B' name='Ball'/>")
    assert checks(proto) == []                                                            # the USE names its prototype


def test_a_set_entry_left_as_metadata():
    item = "<WorldInfo><MetadataSet name='item' containerField='metadata'><MetadataString name='a' containerField='value'/>{}</MetadataSet></WorldInfo>"
    assert checks(item.format("<MetadataFloat name='price' value='3' containerField='metadata'/>")) == ["set-entry-as-metadata"]
    assert checks(item.format("<MetadataFloat name='price' value='3'/>")) == ["set-entry-as-metadata"]
    assert checks(item.format("<MetadataFloat name='price' value='3' containerField='value'/>")) == []
    alone = "<WorldInfo><MetadataSet name='item'><MetadataString name='about' containerField='metadata'/></MetadataSet></WorldInfo>"
    assert checks(alone) == []                                                            # metadata about the set, and no entries


# ---------------------------------------------------------------- wrong complaints on legal files in blind court 5
def _all(text):
    return [d.check for d in semantic_diagnostics(text)]


def test_immersive_covers_what_its_component_levels_cover():
    doc = "<X3D profile='{}' version='4.0'><head/><Scene><Shape><Appearance>{}</Appearance><Box/></Shape></Scene></X3D>"
    tex = "<ImageTexture url='\"a.png\"'><TextureProperties boundaryModeS='REPEAT'/></ImageTexture>"
    assert "profile-component" not in _all(doc.format("Immersive", tex))                # Texturing 2, Immersive has 3
    assert "profile-component" not in _all(doc.format("Immersive", "<PhysicalMaterial/>"))   # Shape 2
    assert "profile-component" in _all(doc.format("Interchange", "<PhysicalMaterial/>"))     # Interchange has Shape 1
    flat = "<X3D profile='Immersive' version='4.0'><head/><Scene><Shape><ArcClose2D/></Shape></Scene></X3D>"
    assert "profile-component" in _all(flat)                                            # Geometry2D 2, Immersive has 1


def test_an_empty_group_that_is_meant():
    scene = "<X3D profile='Full' version='4.0'><head/><Scene>{}</Scene></X3D>"
    ball = "<Shape><Appearance><Material/></Appearance><Sphere/></Shape>"
    assert "empty-group" not in _all(scene.format(f"<LOD range='10'>{ball}<Group/></LOD>"))
    assert "empty-group" not in _all(scene.format(f"<Switch whichChoice='0'>{ball}<Group/></Switch>"))
    filled = ("<Group DEF='Bin'/><Script DEF='S'><field name='bin' type='SFNode' accessType='initializeOnly'>"
              "<Group USE='Bin'/></field></Script>")
    assert "empty-group" not in _all(scene.format(filled))
    assert "empty-group" in _all(scene.format(f"{ball}<Group/>"))
    assert "empty-group" in _all(scene.format(f"{ball}<Group DEF='Unused'/>"))

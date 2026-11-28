"""Ranges and closed lists read from the X3D object model (validation/model_checks.py).

Written from no test set: the cases are the kinds of field the grid probe in x3d.loom flywheel/court-5/grid found
that the schema lets through (vectors, arrays, exclusive bounds, index sentinels, string lists). Each has the
mistake, its corrected twin, and the cases the checks must leave alone."""
import math

from validation.semantic import semantic_diagnostics
from validation.validate import validate_xml

NAMES = ("field-out-of-range", "field-value-not-listed", "switched-off-for-good", "low-above-high",
         "background-angles-not-rising")
BALL = "<Shape><Appearance><Material/></Appearance><Sphere/></Shape>"


def scene(body, head=""):
    return f"<X3D profile='Full' version='4.0'><head>{head}</head><Scene>{body}</Scene></X3D>"


def checks(body, head=""):
    return [(d.level, d.check) for d in semantic_diagnostics(scene(body, head)) if d.check in NAMES]


def messages(body):
    return [d.message for d in semantic_diagnostics(scene(body)) if d.check in NAMES]


WARN = [("warning", "field-out-of-range")]


# ------------------------------------------------------------------ ranges the schema cannot judge
def test_vector_below_its_minimum():
    assert checks("<PointLight attenuation='-1 0 0'/>" + BALL) == WARN
    assert checks("<PointLight attenuation='1 0 0'/>" + BALL) == []


def test_the_schema_lets_that_vector_through():
    assert validate_xml(scene("<PointLight attenuation='-1 0 0'/>" + BALL))["valid"] is True


def test_array_above_its_maximum():
    sky = "<Background skyColor='0 0 1 0 0 0.5' skyAngle='{}'/>"
    assert checks(sky.format("2.4")) == [] and checks(sky.format("3.5")) == WARN
    ground = "<Background groundColor='0 1 0 0 0.5 0' groundAngle='{}'/>"
    assert checks(ground.format("1.5")) == [] and checks(ground.format("2.4")) == WARN


def test_message_names_field_value_and_range():
    (m,) = messages("<Background groundColor='0 1 0 0 0.5 0' groundAngle='2.4'/>")
    assert "groundAngle" in m and "2.4" in m and "at least 0" in m and "at most 1.5708" in m


def test_exclusive_bound_is_not_allowed_itself():
    curve = "<Shape><NurbsCurve order='3' knot='0 0 0 1 1 1' weight='{}'><Coordinate point='0 0 0 1 1 0 2 0 0'/></NurbsCurve></Shape>"
    assert checks(curve.format("1 0 1")) == WARN
    assert checks(curve.format("1 0.5 1")) == []


def test_index_sentinel_is_legal_and_one_below_it_is_not():
    ifs = ("<Shape><IndexedFaceSet coordIndex='0 1 2 -1' colorPerVertex='false' colorIndex='{}'>"
           "<Coordinate point='0 0 0 1 0 0 0 1 0'/><Color color='1 0 0'/></IndexedFaceSet></Shape>")
    assert checks(ifs.format("0 -1")) == []
    assert checks(ifs.format("-2")) == WARN


def test_sensor_size_below_zero():
    assert checks("<ProximitySensor size='-1 -1 -1'/>") == WARN
    assert checks("<ProximitySensor size='10 10 10'/>") == []


def test_unit_vector_fields_are_a_note():
    assert checks("<ParticleSystem><ConeEmitter direction='0 2 0'/></ParticleSystem>") == [("info", "field-out-of-range")]
    assert checks("<ParticleSystem><ConeEmitter direction='0 1 0'/></ParticleSystem>") == []


def test_clip_plane_distance_is_not_bounded():
    assert checks("<ClipPlane plane='0 1 0 72.5'/>" + BALL) == []
    assert checks("<ClipPlane plane='0 2 0 0'/>" + BALL) == [("info", "field-out-of-range")]


def test_a_file_with_its_own_angle_unit_is_left_alone():
    head = "<unit category='angle' name='degree' conversionFactor='0.0174532925'/>"
    assert checks("<Background skyColor='0 0 1 0 0 0.5' skyAngle='90'/>", head) == []


def test_colours_are_left_to_the_colour_check():
    found = [d.check for d in semantic_diagnostics(scene("<Shape><Appearance><Material diffuseColor='2 0 0'/></Appearance><Sphere/></Shape>"))]
    assert "colour-out-of-range" in found and "field-out-of-range" not in found


def test_use_and_absent_fields_are_quiet():
    assert checks("<PointLight DEF='L'/><PointLight USE='L'/>" + BALL) == []


# ------------------------------------------------------------------ closed lists
def test_string_not_in_its_list():
    pick = "<LinePickSensor matchCriterion='{}'/>"
    assert checks(pick.format("SOMETIMES")) == [("warning", "field-value-not-listed")]
    assert checks(pick.format("MATCH_ANY")) == []


def test_near_miss_gets_a_suggestion():
    (m,) = messages("<RigidBodyCollection><CollisionCollection containerField='collider' appliedParameters='\"SLIP_1\"'/></RigidBodyCollection>")
    assert "SLIP-1" in m and "Did you mean" in m


def test_open_lists_are_left_alone():
    assert checks("<NavigationInfo type='\"MY_OWN_MODE\" \"ANY\"'/>") == []


def test_every_listed_value_passes():
    for v in ("MAX", "MIN", "AVERAGE"):
        assert checks(f"<VolumeData><ProjectionVolumeStyle type='{v}'/></VolumeData>") == []
    assert checks("<VolumeData><ProjectionVolumeStyle type='BRIGHTEST'/></VolumeData>") == [("warning", "field-value-not-listed")]


def test_the_angle_tops_are_the_ones_the_model_states():
    from validation.model_checks import _tables
    assert math.isclose(_tables()[0]["Background"]["groundAngle"][2], math.pi / 2, abs_tol=1e-3)


# ------------------------------------------------------------------ switched off for good
OFF = [("info", "switched-off-for-good")]
CLOCK = ("<Transform DEF='T'>" + BALL + "</Transform><TimeSensor DEF='C' loop='true' {}/>"
         "<PositionInterpolator DEF='P' key='0 1' keyValue='0 0 0 1 1 1'/>"
         "<ROUTE fromNode='C' fromField='fraction_changed' toNode='P' toField='set_fraction'/>"
         "<ROUTE fromNode='P' fromField='value_changed' toNode='T' toField='set_translation'/>")


def test_clock_disabled_and_never_enabled():
    assert checks(CLOCK.format("enabled='false'")) == OFF
    assert checks(CLOCK.format("")) == []


def test_a_route_to_the_switch_makes_it_quiet():
    on = ("<TouchSensor DEF='Touch'/>" + BALL + "<BooleanFilter DEF='F'/>"
          "<ROUTE fromNode='Touch' fromField='isActive' toNode='F' toField='set_boolean'/>"
          "<ROUTE fromNode='F' fromField='inputTrue' toNode='C' toField='set_enabled'/>")
    assert checks(CLOCK.format("enabled='false'") + on) == []


def test_light_that_is_off():
    assert checks("<PointLight on='false'/>" + BALL) == OFF
    assert checks("<PointLight on='true'/>" + BALL) == []


def test_texture_never_loaded():
    tex = "<Shape><Appearance><ImageTexture url='\"a.png\"' load='{}'/></Appearance><Sphere/></Shape>"
    assert checks(tex.format("false")) == OFF and checks(tex.format("true")) == []


def test_pointing_sensors_and_inline_keep_their_own_findings():
    found = [d.check for d in semantic_diagnostics(scene("<Group><TouchSensor DEF='S' enabled='false'/>" + BALL + "</Group>"))]
    assert "sensor-disabled-never-enabled" in found and "switched-off-for-good" not in found
    assert checks("<Inline url='\"a.x3d\"' load='false'/>") == []


def test_hidden_things_are_left_alone():
    assert checks("<Shape visible='false'><Appearance><Material/></Appearance><Sphere/></Shape>") == []


def test_inside_a_prototype_body_is_left_alone():
    proto = ("<ProtoDeclare name='Lamp'><ProtoBody><PointLight on='false'/></ProtoBody></ProtoDeclare>"
             "<ProtoInstance name='Lamp'/>")
    assert checks(proto) == []


# ------------------------------------------------------------------ two older checks widened by the same probe
def test_sequencer_key_and_value_counts():
    seq = "<IntegerSequencer DEF='S' key='0 0.5 1' keyValue='{}'/>"
    names = lambda body: [d.check for d in semantic_diagnostics(scene(body))]
    assert "interpolator-key-length" in names(seq.format("0 1"))
    assert "interpolator-key-length" not in names(seq.format("0 1 2"))


def test_emitter_index_past_its_coordinates():
    em = ("<ParticleSystem><PolylineEmitter coordIndex='{}'><Coordinate point='0 0 0 1 0 0 0 1 0'/></PolylineEmitter></ParticleSystem>")
    names = lambda body: [d.check for d in semantic_diagnostics(scene(body))]
    assert "index-out-of-range" in names(em.format("0 1 7 -1"))
    assert "index-out-of-range" not in names(em.format("0 1 2 -1"))


def test_joint_that_uses_a_missing_def_does_not_crash():
    body = "<RigidBodyCollection><BallJoint USE='Nowhere' containerField='joints'/></RigidBodyCollection>"
    assert "use-undefined-def" in [d.check for d in semantic_diagnostics(scene(body))]


# ------------------------------------------------------------------ relations between two fields of one node
def test_sound_full_volume_region_larger_than_audible_region():
    snd = "<Sound minFront='{}' maxFront='{}'><AudioClip url='\"a.wav\"'/></Sound>"
    assert checks(snd.format(20, 5)) == [("warning", "low-above-high")]
    assert checks(snd.format(5, 20)) == [] and checks(snd.format(5, 5)) == []


def test_disk_hole_wider_than_disk():
    disk = "<Shape><Disk2D innerRadius='{}' outerRadius='{}'/></Shape>"
    assert checks(disk.format(2, 1)) == [("warning", "low-above-high")]
    assert checks(disk.format(0.5, 1)) == []


def test_projector_planes_and_the_automatic_value():
    proj = "<TextureProjector nearDistance='{}' farDistance='{}'/>" + BALL
    assert checks(proj.format(10, 2)) == [("warning", "low-above-high")]
    assert checks(proj.format(1, -1)) == [] and checks(proj.format(-1, 5)) == []


def test_pairs_where_low_above_high_can_be_meant_are_left_alone():
    assert checks("<Shape><Arc2D startAngle='3' endAngle='1'/></Shape>") == []
    assert checks("<AudioClip startTime='5' stopTime='2' url='\"a.wav\"'/>") == []


def test_background_angles_must_rise():
    sky = "<Background skyColor='0 0 1 0 0 0.6 0 0 0.3' skyAngle='{}'/>"
    assert checks(sky.format("1.2 0.6")) == [("warning", "background-angles-not-rising")]
    assert checks(sky.format("0.6 1.2")) == [] and checks(sky.format("0.6 0.6")) == []


def test_key_order_reaches_the_2d_interpolators():
    names = lambda body: [d.check for d in semantic_diagnostics(scene(body))]
    assert "interpolator-key-order" in names("<PositionInterpolator2D key='0 1 0.5' keyValue='0 0 1 1 2 2'/>")
    assert "interpolator-key-order" in names("<EaseInEaseOut key='0 1 0.5' easeInEaseOut='0 0 0 0 0 0'/>")
    assert "interpolator-key-order" not in names("<PositionInterpolator2D key='0 0.5 1' keyValue='0 0 1 1 2 2'/>")


def test_knots_that_go_down_are_seen_without_control_points():
    names = lambda body: [d.check for d in semantic_diagnostics(scene(body))]
    assert "nurbs-knot-order" in names("<Shape><NurbsCurve order='3' knot='0 0 0 1 0.5 1'/></Shape>")
    assert "nurbs-knot-order" not in names("<Shape><NurbsCurve order='3' knot='0 0 0 0.5 1 1'/></Shape>")

from asyncua import ua

from discover_opcua import (
    BASE_REQUIRED_PROFILE_URIS,
    DI_NAMESPACE_URI,
    MACHINERY_NAMESPACE_URI,
    PUMP_BASE_PROFILE_URI,
    PUMPS_NAMESPACE_URI,
    IdentificationCheck,
    PumpEvidence,
    assess_opc40223,
    stable_node_id,
)


def complete_pump(*, under_machines: bool = True) -> PumpEvidence:
    complete = IdentificationCheck(True, True, True)
    device_class = IdentificationCheck(True, True, True, expected_value=True)
    return PumpEvidence(
        path="Objects/Machines/Pump1",
        node_id=f"nsu={PUMPS_NAMESPACE_URI};i=5001",
        under_machines=under_machines,
        identification={
            "ProductInstanceUri": complete,
            "Manufacturer": complete,
            "SerialNumber": complete,
            "DeviceClass": device_class,
        },
        identification_present=True,
    )


def test_assessment_rejects_plain_opcua_server() -> None:
    assessment = assess_opc40223(
        namespace_uris=["http://opcfoundation.org/UA/", "urn:vendor:server"],
        server_profile_uris=[],
        pump_type_available=False,
        machines_object_available=False,
        pumps=[],
    )

    assert assessment.grade == "not_detected"
    assert assessment.certification_verified is False


def test_assessment_reports_incomplete_model_without_instances() -> None:
    assessment = assess_opc40223(
        namespace_uris=[PUMPS_NAMESPACE_URI, MACHINERY_NAMESPACE_URI, DI_NAMESPACE_URI],
        server_profile_uris=[],
        pump_type_available=True,
        machines_object_available=True,
        pumps=[],
    )

    assert assessment.grade == "incomplete_model"


def test_assessment_reports_structural_candidate_without_profile_claim() -> None:
    assessment = assess_opc40223(
        namespace_uris=[PUMPS_NAMESPACE_URI, MACHINERY_NAMESPACE_URI, DI_NAMESPACE_URI],
        server_profile_uris=[],
        pump_type_available=True,
        machines_object_available=True,
        pumps=[complete_pump()],
    )

    assert assessment.grade == "structural_candidate"


def test_assessment_reports_declared_candidate_but_not_certification() -> None:
    assessment = assess_opc40223(
        namespace_uris=[PUMPS_NAMESPACE_URI, MACHINERY_NAMESPACE_URI, DI_NAMESPACE_URI],
        server_profile_uris=[PUMP_BASE_PROFILE_URI, *BASE_REQUIRED_PROFILE_URIS],
        pump_type_available=True,
        machines_object_available=True,
        pumps=[complete_pump()],
    )

    assert assessment.grade == "declared_base_candidate"
    assert assessment.certification_verified is False


def test_stable_node_id_uses_namespace_uri() -> None:
    node_id = ua.NodeId("P1_309_ActualSpd", 1)

    assert stable_node_id(node_id, ["http://opcfoundation.org/UA/", "urn:test"]) == (
        "nsu=urn:test;s=P1_309_ActualSpd"
    )

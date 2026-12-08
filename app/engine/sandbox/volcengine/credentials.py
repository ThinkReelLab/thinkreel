# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import json
import os
from typing import Optional, Any

from app.engine.sandbox.volcengine.client import request


def AssumeRole(
        account_id: str,
        region: str,
        service_role: str,
        duration_seconds: Optional[int] = 900,
        policy: Optional[dict[str, Any]] = None,
        ak: Optional[str] = None,
        sk: Optional[str] = None
) -> dict[str, Any]:
    """扮演一个角色（Role），返回代表该角色身份的临时凭证。

    使用临时凭证请求其他 OpenAPI 时，需要带上 X-Security-Token 请求头，
    该请求头的值为返回结果中的 SessionToken 字段值。

    Args:
        sk: 服务账号SK
        ak: 服务账号AK
        service_role:
        account_id: 账号ID
        region: 区域
        duration_seconds: 临时秘钥时长，最小900s，默认3600s，最大12h
        policy: 内联权限策略，用于进一步限制临时凭证的权限

    Returns:
        包含临时凭证信息的字典，结构如下：
        {
            "Credentials": {
                "CurrentTime": "生成时间",
                "ExpiredTime": "过期时间",
                "AccessKeyId": "临时凭证AK",
                "SecretAccessKey": "临时凭证SK",
                "SessionToken": "临时凭证Token"
            },
            "AssumedRoleUser": {
                "Trn": "当前身份完整的Trn表述",
                "AssumedRoleId": "由Role信息和Session内部组成的当前身份ID"
            }
        }

    Raises:
        Exception: 当API调用失败时抛出异常

    Assume a role and return temporary credentials representing that role.

    Requests to other OpenAPIs using these credentials must include X-Security-Token set to Credentials.SessionToken.

    Args:
        sk: Service account secret key.
        ak: Service account access key.
        service_role: Role to assume.
        account_id: Account ID.
        region: Region.
        duration_seconds: Credential lifetime; minimum 900 seconds, default 3600 seconds, maximum 12 hours.
        policy: Inline policy further restricting credential permissions.

    Returns:
        A dictionary containing Credentials (CurrentTime, ExpiredTime, AccessKeyId, SecretAccessKey, SessionToken) and AssumedRoleUser (Trn and AssumedRoleId).

    Raises:
        Exception: If the API call fails.
    """
    role_trn = f"trn:iam::{account_id}:role/{service_role}"

    # 构建查询参数
    # Build query parameters.
    query_params = {
        "Action": "AssumeRole",
        "Version": "2018-01-01",
        "RoleTrn": role_trn,
        "RoleSessionName": "sandbox"
    }

    # 可选参数
    # Optional parameters.
    if duration_seconds is not None:
        query_params["DurationSeconds"] = str(duration_seconds)

    # 构建请求体（如果提供了内联策略）
    # Build the request body when an inline policy is supplied.
    body = {}
    if policy is not None:
        body["Policy"] = json.dumps(policy)

    try:
        env = os.getenv("ENV")
        if env == "dev" or env == "qa" or env == "stg":
            ak = ak or os.getenv("SERVERLESS_SERVICE_ACCESS_KEY")
            sk = sk or os.getenv("SERVERLESS_SERVICE_SECRET_KEY")
            host = "iam.volcengineapi.com"
        else:
            ak = ak or os.getenv("SERVERLESS_INNER_ACCESS_KEY")
            sk = sk or os.getenv("SERVERLESS_INNER_SECRET_KEY")
            host = f"sts.{region}.innerapi.commonpcs.com"

        if not ak or not sk:
            raise Exception("Serverless access key or secret key not set in environment variables")

        # 调用STS服务（延迟导入，避免循环依赖）
        # Call STS with a deferred import to avoid circular dependencies.
        response = request(
            service="sts",
            action="AssumeRole",
            version="2018-01-01",
            region=region,
            endpoint=host,
            method="GET",
            query=query_params,
            body=body if body else None,
            ak=ak,
            sk=sk,
        )

        # 解析响应
        # Parse the response.
        response_data = response

        # 检查是否有错误
        # Check for errors.
        if "ResponseMetadata" in response_data and "Error" in response_data["ResponseMetadata"]:
            error_info = response_data["ResponseMetadata"]["Error"]
            raise Exception(
                f"STS API Error: {error_info.get('Code', 'Unknown')} - {error_info.get('Message', 'Unknown error')}")

        # 返回结果部分
        # Return the result section.
        if "Result" in response_data:
            return response_data["Result"]
        else:
            raise Exception("Invalid response format: missing 'Result' field")

    except Exception as e:
        raise RuntimeError(f"Failed to assume role: {str(e)}") from e


def get_temporary_credentials(
        account_id: str,
        region: str,
        service_role: str,
        duration_seconds: Optional[int] = None,
        policy: Optional[dict[str, Any]] = None,
        ak: Optional[str] = None,
        sk: Optional[str] = None
) -> dict[str, str]:
    """获取临时凭证的简化函数，返回可直接使用的凭证信息。

    Args:
        ak: 服务账号AK
        sk: 服务账号SK
        account_id: 账号ID
        service_role: 服务角色
        region: 区域
        duration_seconds: 临时秘钥时长
        policy: 内联权限策略

    Returns:
        包含临时凭证的字典：
        {
            "AccessKeyId": "临时凭证AK",
            "SecretAccessKey": "临时凭证SK",
            "SessionToken": "临时凭证Token",
        }

    Convenience function returning temporary credentials ready for use.

    Args:
        ak: Service account access key.
        sk: Service account secret key.
        account_id: Account ID.
        service_role: Service role.
        region: Region.
        duration_seconds: Credential lifetime.
        policy: Inline permission policy.

    Returns:
        A dictionary with AccessKeyId, SecretAccessKey and SessionToken.
    """
    # 调用 STS API 获取新凭证
    # Call the STS API to obtain new credentials.
    result = AssumeRole(
        account_id=account_id,
        region=region,
        service_role=service_role,
        duration_seconds=duration_seconds,
        policy=policy,
        ak=ak,
        sk=sk,
    )

    credentials = result["Credentials"]

    # 构建返回的凭证信息
    # Build the returned credential information.
    credential_info = {
        "AccessKeyId": credentials["AccessKeyId"],
        "SecretAccessKey": credentials["SecretAccessKey"],
        "SessionToken": credentials["SessionToken"],
    }
    return credential_info

if __name__ == "__main__":
    get_temporary_credentials(
        account_id="2100005493",
        region="cn-beijing",
        service_role="EMRServiceRoleTestLYC",
        duration_seconds=12*60*60,
    )

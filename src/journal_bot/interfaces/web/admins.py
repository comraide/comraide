"""Admin account management endpoints over the admin repository port."""

from fastapi import APIRouter, HTTPException, status

from journal_bot.infrastructure.security import hash_password
from journal_bot.interfaces.web.deps import AdminDep, StateDep
from journal_bot.interfaces.web.schemas import AdminCreateRequest, AdminOut, PasswordResetRequest

router = APIRouter(prefix="/api/admins", tags=["admins"])


@router.get("")
async def list_admins(admin: AdminDep, state: StateDep) -> list[AdminOut]:
    async with state.uow_factory() as uow:
        accounts = await uow.admins.list_admins()
    return [AdminOut(id=row.id, email=row.email, created_at=row.created_at) for row in accounts]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_admin(
    payload: AdminCreateRequest,
    admin: AdminDep,
    state: StateDep,
) -> AdminOut:
    email = payload.email.strip().lower()
    async with state.uow_factory() as uow:
        account = await uow.admins.create_admin(
            email=email, password_hash=hash_password(payload.password)
        )
        if account is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="an admin with this email already exists",
            )
        await uow.commit()
    return AdminOut(id=account.id, email=account.email, created_at=account.created_at)


@router.post("/{admin_id}/password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    admin_id: int,
    payload: PasswordResetRequest,
    admin: AdminDep,
    state: StateDep,
) -> None:
    async with state.uow_factory() as uow:
        updated = await uow.admins.update_password(
            admin_id=admin_id, password_hash=hash_password(payload.password)
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="admin not found",
            )
        await uow.commit()


@router.delete("/{admin_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_admin(
    admin_id: int,
    admin: AdminDep,
    state: StateDep,
) -> None:
    if admin_id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="you cannot delete your own account",
        )
    async with state.uow_factory() as uow:
        count = await uow.admins.count_admins()
        target = await uow.admins.get_admin(admin_id)
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="admin not found",
            )
        if count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="the last admin account cannot be deleted",
            )
        await uow.admins.delete_admin(admin_id)
        await uow.commit()

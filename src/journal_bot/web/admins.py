from fastapi import APIRouter, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.expression import delete, func, select

from journal_bot.admin_security import hash_password
from journal_bot.persistence import AdminRow
from journal_bot.web.deps import AdminDep, StateDep
from journal_bot.web.schemas import AdminCreateRequest, AdminOut, PasswordResetRequest

router = APIRouter(prefix="/api/admins", tags=["admins"])


@router.get("")
async def list_admins(admin: AdminDep, state: StateDep) -> list[AdminOut]:
    async with state.session_factory() as session:
        rows = await session.execute(select(AdminRow).order_by(AdminRow.id))
        return [
            AdminOut(id=row.id, email=row.email, created_at=row.created_at)
            for row in rows.scalars()
        ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_admin(
    payload: AdminCreateRequest,
    admin: AdminDep,
    state: StateDep,
) -> AdminOut:
    email = payload.email.strip().lower()
    async with state.session_factory() as session:
        new_admin = AdminRow(email=email, password_hash=hash_password(payload.password))
        session.add(new_admin)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="an admin with this email already exists",
            ) from None
        await session.refresh(new_admin)
        return AdminOut(
            id=new_admin.id,
            email=new_admin.email,
            created_at=new_admin.created_at,
        )


@router.post("/{admin_id}/password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    admin_id: int,
    payload: PasswordResetRequest,
    admin: AdminDep,
    state: StateDep,
) -> None:
    async with state.session_factory() as session:
        target = await session.get(AdminRow, admin_id)
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="admin not found",
            )
        target.password_hash = hash_password(payload.password)
        await session.commit()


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
    async with state.session_factory() as session:
        count_row = await session.execute(select(func.count()).select_from(AdminRow))
        count = count_row.scalar_one()
        target = await session.get(AdminRow, admin_id)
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
        await session.execute(delete(AdminRow).where(AdminRow.id == admin_id))
        await session.commit()
